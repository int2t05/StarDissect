# 应用装配:单进程 FastAPI;定时刷新列表与队列循环随 lifespan 启动
import asyncio
import contextlib
import logging
import logging.handlers
import os
from contextlib import asynccontextmanager

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import config
from app.agents import runner
from app.api import routes
from app.db import connect, init_db
from app.tasks import queue

logger = logging.getLogger("stardissect")


def setup_logging() -> None:
    # 可观测性基座:stdout + 轮转文件双路输出;uvicorn 日志并入同管道;幂等(测试多次装配)
    config.logs_dir().mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handlers = [logging.StreamHandler(), logging.handlers.RotatingFileHandler(
        config.logs_dir() / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")]
    root.setLevel(logging.INFO)
    for h in handlers:
        h.setFormatter(fmt)
        root.addHandler(h)
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    access = logging.getLogger("uvicorn.access")  # 访问日志量大,降噪保护轮转文件
    access.handlers.clear()
    access.setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def _step_once() -> bool:
    # 工作线程内自建自管连接(sqlite 严格同线程)
    conn = connect(config.db_path())
    try:
        return queue.step(conn, _execute)
    finally:
        conn.close()


async def _queue_loop():
    # 服务循环:无任务时间歇;异常记日志后重试,不静默假活
    while True:
        try:
            stepped = await asyncio.to_thread(_step_once)
            await asyncio.sleep(config.QUEUE_INTERVAL_ACTIVE if stepped else config.QUEUE_INTERVAL_IDLE)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("队列循环异常,%.0fs 后重试", config.QUEUE_RETRY_ON_ERROR)
            await asyncio.sleep(config.QUEUE_RETRY_ON_ERROR)


def _execute(task_id: int):
    # 同步桥:工作线程独立连接
    conn = connect(config.db_path())
    task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    repo = conn.execute("SELECT * FROM repos WHERE id=?", (task["repo_id"],)).fetchone()
    logger.info("任务开始 id=%s repo=%s turn_limit=%s time_limit=%ss", task_id, repo["full_name"], task["turn_limit"], task["time_limit_sec"])
    try:
        return asyncio.run(runner.run_task(conn, task, repo))
    except Exception:
        logger.exception("任务执行异常 id=%s repo=%s", task_id, repo["full_name"])
        raise


async def _scheduled_refresh():
    # 定时刷新列表:进行中或未配凭据则跳过本轮;失败记日志,下轮重试
    conn = connect(config.db_path())
    try:
        if routes._flag(conn, "refreshing") == "1":
            return
        settings = config.load_settings(conn)
        token = settings.get("github_token")
        star_list = settings.get("github_star_list")
        if not token:
            logger.info("定时刷新跳过:未配置 GITHUB_TOKEN")
            return
        routes._set_flag(conn, "refreshing", "1")
    finally:
        conn.close()
    from app import refresh

    try:
        await refresh.refresh(connect(config.db_path()), token, star_list)
    except Exception:
        logger.exception("定时刷新失败(下轮重试)")
    finally:
        done = connect(config.db_path())
        routes._set_flag(done, "refreshing", "0")
        done.close()


class _SiteFiles(StaticFiles):
    """报告站静态文件:一律要求浏览器每次校验(ETag 命中即 304)。
    StaticFiles 默认不发 Cache-Control,浏览器会按启发式把旧站的 CSS/JS 缓存最长一天;
    换版后新页面配上旧样式,看起来就是「CSS 失效」。"""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(data_dir: str | None = None, workers: bool = True) -> FastAPI:
    if data_dir:
        os.environ["STARDISSECT_DATA"] = data_dir
    config.load_env()
    setup_logging()
    init_db(config.db_path())
    _seed_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        conn = connect(config.db_path())  # 生命周期内自建自管(事件循环线程)
        recovered = queue.recover(conn)
        if recovered:
            logger.info("启动恢复:%d 个中断任务,下次刷新列表时重新排队", recovered)
        routes._set_flag(conn, "refreshing", "0")  # 崩溃残留复位,手动/定时刷新不再卡死
        for key, hint in (("github_token", "列表刷新不可用"), ("ai_model", "分析任务不可用")):
            if key not in config.load_settings(conn):
                logger.warning("启动自检:未配置 %s,%s", key.upper(), hint)
        # 报告站产物缺失时先构建一次(空站也给出首页);测试用 STARDISSECT_SITE_REBUILD=0 关停
        if os.environ.get("STARDISSECT_SITE_REBUILD") != "0" and not config.reports_site_dist().exists():
            from app import site

            site.build_site(conn)
        conn.close()
        scheduler = None
        loop_task = None
        if workers:
            loop_task = asyncio.create_task(_queue_loop())
            scheduler = AsyncIOScheduler()
            scheduler.add_job(_scheduled_refresh, "cron", **config.REFRESH_CRON)
            scheduler.start()
            logger.info("定时刷新已注册:每 8 小时刷新仓库列表(cron %s)", config.REFRESH_CRON)
        yield
        if loop_task:
            loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await loop_task  # 等待循环退出,消除与调度器的关闭竞态
            logger.warning("停机:进行中任务将标记中断,下次刷新列表时重新排队")
        if scheduler:
            scheduler.shutdown(wait=False)

    app = FastAPI(title="StarDissect", lifespan=lifespan)
    app.include_router(routes.router)
    app.include_router(routes.public)
    # 阅读站是唯一的前端;目录可能还不存在(启动时构建),所以不检查目录
    app.mount("/reports", _SiteFiles(directory=config.reports_site_dist(), html=True, check_dir=False), name="reports")
    return app


def _seed_settings() -> None:
    # .env / 环境变量 → settings 表:以环境为准写入,界面不再有设置页
    conn = connect(config.db_path())
    for env_key, key in config.ENV_SEED_MAP.items():
        value = os.environ.get(env_key)
        if value:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
    conn.commit()
    conn.close()


# uvicorn 入口:uvicorn app.main:app(仓库根运行)
app = create_app()
