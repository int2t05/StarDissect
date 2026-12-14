# star 同步:全量拉取本人 star 列表,新仓库入列(gidgethub + httpx)
# 只增不删:取消 star 不做任何处理;删除报告由用户手动发起(见 api/routes.py)
import asyncio
import logging
import sqlite3

import httpx
from gidgethub import httpx as gh_httpx

from app import net
from app.db import insert_repo

logger = logging.getLogger("stardissect.sync")

STAR_ACCEPT = "application/vnd.github.star+json"


def apply_stars(conn: sqlite3.Connection, items: list[dict]) -> int:
    """把一轮 star 全量数据(结构=GitHub /user/starred 项:{starred_at, repo})里的新仓库入列;
    fork/archive 跳过,已在列表里的不重复(若是榜单导入的,顺手补上 github_id)。返回新增数。"""
    added = 0
    for item in items:
        repo = item["repo"]
        if repo.get("fork") or repo.get("archived"):
            continue
        repo_id = insert_repo(conn, repo["id"], repo["full_name"], repo.get("description"),
                              repo.get("language"), repo.get("default_branch"))
        if repo_id is not None:
            added += 1
        else:
            conn.execute(
                "UPDATE repos SET github_id=? WHERE full_name=? COLLATE NOCASE AND github_id IS NULL",
                (repo["id"], repo["full_name"]),
            )
    conn.commit()
    logger.info("star 同步:新增 %s", added)
    return added


async def fetch_stars(token: str) -> list[dict]:
    """拉取本人 star 全量列表;网络抖动时整轮重试(分页中途断开就前功尽弃,所以按整轮重来)。
    限流、凭据失效等 HTTP 错误不重试,如实上抛。"""
    last: Exception | None = None
    for attempt in range(1, net.ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient() as session:
                # 签名:GitHubAPI(client, requester, *, oauth_token=...)
                gh = gh_httpx.GitHubAPI(session, "stardissect", oauth_token=token)
                return [item async for item in gh.getiter("/user/starred", accept=STAR_ACCEPT)]
        except httpx.TransportError as e:
            last = e
            if attempt < net.ATTEMPTS:
                wait = net.BACKOFF_SEC * attempt
                logger.warning("star 列表拉取失败(第 %s 次,%ss 后重试):%s", attempt, wait, type(e).__name__)
                await asyncio.sleep(wait)
    raise last
