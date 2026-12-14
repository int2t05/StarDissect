# star 同步:全量拉取本人 star 列表,新仓库入列(gidgethub + httpx)
# 只增不删:取消 star 不做任何处理;删除报告由用户手动发起(见 api/routes.py)
import logging
import sqlite3

import httpx
from gidgethub import httpx as gh_httpx

from app.db import insert_repo

logger = logging.getLogger("stardissect.sync")

STAR_ACCEPT = "application/vnd.github.star+json"


def apply_stars(conn: sqlite3.Connection, items: list[dict]) -> int:
    """把一轮 star 全量数据(结构=GitHub /user/starred 项:{starred_at, repo})里的新仓库入列;
    fork/archive 跳过,已在列表里的不重复。返回新增数。"""
    added = 0
    for item in items:
        repo = item["repo"]
        if repo.get("fork") or repo.get("archived"):
            continue
        repo_id = insert_repo(conn, repo["id"], repo["full_name"], repo.get("description"),
                              repo.get("language"), repo.get("default_branch"))
        if repo_id is not None:
            added += 1
    conn.commit()
    logger.info("star 同步:新增 %s", added)
    return added


async def fetch_stars(token: str) -> list[dict]:
    """拉取本人 star 全量列表;失败(限流、凭据失效、网络)如实上抛,调用方决定如何处理。"""
    async with httpx.AsyncClient() as session:
        # 签名:GitHubAPI(client, requester, *, oauth_token=...)
        gh = gh_httpx.GitHubAPI(session, "stardissect", oauth_token=token)
        return [item async for item in gh.getiter("/user/starred", accept=STAR_ACCEPT)]
