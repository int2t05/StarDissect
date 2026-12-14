# 应用配置:路径与运行参数(STARDISSECT_DATA 可注入;.env 加载不入库)
import os
from pathlib import Path

_ENV_LOADED = False

# .env 键 → settings 表键(以 .env / 环境变量为准,启动时写入 settings 表)
ENV_SEED_MAP = {
    "AI_BASE_URL": "ai_base_url",
    "AI_API_KEY": "ai_api_key",
    "AI_MODEL": "ai_model",
    "GITHUB_TOKEN": "github_token",
    "TAVILY_API_KEY": "tavily_api_key",
    "EXA_API_KEY": "exa_api_key",
}

# 分析任务
TASK_TURN_LIMIT = 80            # 检索核实链接与竞品资料需要轮次
TASK_TIME_LIMIT_SEC = 1800
TASK_AUTO_RETRY_MAX = 3         # 网络类失败自动重排上限
TASK_TURN_ESCALATE_CAP = 160    # 轮次上限失败后的加倍预算封顶
MODEL_MAX_TOKENS = 32768        # 网关默认输出上限会导致 IncompleteToolCall,显式放宽

# 队列循环
QUEUE_INTERVAL_ACTIVE = 0.2     # 有任务时的轮询间隔(秒)
QUEUE_INTERVAL_IDLE = 2.0       # 空闲轮询间隔
QUEUE_RETRY_ON_ERROR = 5.0      # 循环异常后的重试间隔

# 列表刷新:每 8 小时自动一轮(star 同步 + Trending 读取 + 补排缺报告的仓库)
REFRESH_CRON = {"hour": "*/8", "minute": 17}

# 仓库快照(README/文档/工程清单,经 GitHub API 取;不克隆源码)
SNAPSHOT_ATTEMPTS = 4           # 快照拉取的网络抖动重试次数
SNAPSHOT_BACKOFF_SEC = 5        # 重试退避间隔
MAX_TREE_ENTRIES = 400          # 目录树摘要最多保留的条目数
MAX_DOC_CHARS = 10000           # 单个文档/清单文件返回的字符上限
MAX_WEB_CHARS = 8000            # 单个网页返回的字符上限
MAX_DEEP_PAGES = 5

SEARCH_MAX_LIMIT = 50

# Trending 榜单来源(auto-trend 静态站;测试可整体替换)
TRENDING_SITE = os.environ.get("STARDISSECT_TRENDING_URL", "https://int2t05.github.io/auto-trend")
TRENDING_CACHE_TTL_SEC = 600    # 已抓取日报的内存缓存时长
TRENDING_IMPORT_MAX = 50        # 单次导入的仓库数上限

# 中文排版校验白名单(产品名官方拼写所在行豁免中英/数字间距规则)
TYPOGRAPHY_WHITELIST = {"GitHub", "GitLab", "TypeScript"}


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_env() -> None:
    """加载仓库根 .env(KEY=VALUE,不覆盖已有环境变量);幂等。"""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    env_file = repo_root() / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())
    _ENV_LOADED = True


def load_settings(conn) -> dict:
    """运行配置:.env / 环境变量优先,其次 settings 表里已有的值(存量部署的密钥在表里)。"""
    stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
    for env_key, key in ENV_SEED_MAP.items():
        value = os.environ.get(env_key)
        if value:
            stored[key] = value
    return stored


def data_dir() -> Path:
    return Path(os.environ.get("STARDISSECT_DATA", str(repo_root() / "data")))


def db_path() -> Path:
    return data_dir() / "app.db"


def logs_dir() -> Path:
    return data_dir() / "logs"


def reports_site_dist() -> Path:
    return repo_root() / "reports-site" / "dist"
