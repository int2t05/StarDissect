# star 同步:拉取本人 star 列表(全量 /user/starred 或指定 GitHub Star List),新仓库入列
# 只增不删:取消 star 不做任何处理;删除报告由用户手动发起(见 api/routes.py)
import asyncio
import logging
import re
import sqlite3
from urllib.parse import urlparse

import httpx
from gidgethub import httpx as gh_httpx

from app import net
from app.db import insert_repo

logger = logging.getLogger("stardissect.sync")

STAR_ACCEPT = "application/vnd.github.star+json"
GRAPHQL_URL = "https://api.github.com/graphql"
_LIST_PATH_RE = re.compile(r"^/stars/([^/]+)/lists/([^/]+)/?$")

_LISTS_QUERY_USER = """
query($login: String!) {
  user(login: $login) {
    lists(first: 100) {
      nodes { id name slug }
    }
  }
}
"""

_LISTS_QUERY_VIEWER = """
query {
  viewer {
    lists(first: 100) {
      nodes { id name slug }
    }
  }
}
"""

_LIST_ITEMS_QUERY = """
query($listId: ID!, $after: String) {
  node(id: $listId) {
    ... on UserList {
      items(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          ... on Repository {
            databaseId
            nameWithOwner
            description
            primaryLanguage { name }
            defaultBranchRef { name }
            isFork
            isArchived
          }
        }
      }
    }
  }
}
"""


def parse_star_list_targets(spec: str | None) -> list[tuple[str | None, str]]:
    """解析 GITHUB_STAR_LIST 配置(支持逗号分隔):
    - 完整 URL: https://github.com/stars/<login>/lists/<slug> -> (login, slug)
    - 列表 slug: useful -> (None, 'useful') (使用当前 token 对应的 viewer)
    """
    if not spec or not spec.strip():
        return []
    targets: list[tuple[str | None, str]] = []
    for raw in spec.split(","):
        entry = raw.strip()
        if not entry:
            continue
        if entry.startswith(("http://", "https://")):
            parsed = urlparse(entry)
            if parsed.netloc.lower() not in ("github.com", "www.github.com"):
                raise ValueError(f"不支持的 star list 域名: {entry}")
            match = _LIST_PATH_RE.match(parsed.path)
            if not match:
                raise ValueError(f"无法解析 star list URL: {entry}")
            targets.append((match.group(1), match.group(2)))
        elif "/" in entry or any(ch.isspace() for ch in entry):
            raise ValueError(f"无法解析 star list 配置: {entry}")
        else:
            targets.append((None, entry))
    return targets


async def _graphql(session: httpx.AsyncClient, token: str, query: str, variables: dict) -> dict:
    """调用 GitHub GraphQL API;仅返回 data,遇到 HTTP/GraphQL 错误直接上抛。"""
    resp = await session.post(
        GRAPHQL_URL,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        json={"query": query, "variables": variables},
        timeout=30.0,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        msg = "; ".join(str(e.get("message") or e) for e in payload["errors"])
        raise RuntimeError(f"GitHub GraphQL 错误: {msg}")
    return payload.get("data") or {}


def _repo_node_to_star_item(node: dict) -> dict:
    """将 GraphQL Repository 节点转为与 /user/starred 一致的 {starred_at, repo} 结构。"""
    return {
        "starred_at": None,
        "repo": {
            "id": node["databaseId"],
            "full_name": node["nameWithOwner"],
            "description": node.get("description"),
            "language": (node.get("primaryLanguage") or {}).get("name"),
            "default_branch": (node.get("defaultBranchRef") or {}).get("name"),
            "fork": bool(node.get("isFork")),
            "archived": bool(node.get("isArchived")),
        },
    }


async def fetch_star_list(
    token: str,
    slug: str,
    login: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict]:
    """经 GitHub GraphQL API 拉取指定 Star List 的全部仓库(自动翻页)。"""
    last: Exception | None = None
    for attempt in range(1, net.ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(transport=transport) as session:
                if login:
                    data = await _graphql(session, token, _LISTS_QUERY_USER, {"login": login})
                    owner_data = data.get("user")
                else:
                    data = await _graphql(session, token, _LISTS_QUERY_VIEWER, {})
                    owner_data = data.get("viewer")
                lists = ((owner_data or {}).get("lists") or {}).get("nodes") or []
                target = next((lst for lst in lists if lst and str(lst.get("slug", "")).lower() == slug.lower()), None)
                if target is None:
                    who = login or "当前账号"
                    raise RuntimeError(f"未找到 Star List: {who}/{slug}")
                items: list[dict] = []
                cursor: str | None = None
                while True:
                    page_data = await _graphql(session, token, _LIST_ITEMS_QUERY, {"listId": target["id"], "after": cursor})
                    conn_data = ((page_data.get("node") or {}).get("items") or {})
                    for node in conn_data.get("nodes") or []:
                        if node and "databaseId" in node and "nameWithOwner" in node:
                            items.append(_repo_node_to_star_item(node))
                    page_info = conn_data.get("pageInfo") or {}
                    if not page_info.get("hasNextPage"):
                        break
                    cursor = page_info.get("endCursor")
                return items
        except httpx.TransportError as e:
            last = e
            if attempt < net.ATTEMPTS:
                wait = net.BACKOFF_SEC * attempt
                logger.warning("star list 拉取失败(第 %s 次,%ss 后重试):%s", attempt, wait, type(e).__name__)
                await asyncio.sleep(wait)
    raise last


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


async def fetch_stars(token: str, star_list: str | None = None) -> list[dict]:
    """拉取本人 star 列表;指定 star_list 时仅拉取对应 Star List(支持多个逗号分隔),否则拉取全量 /user/starred。
    网络抖动时整轮重试;限流、凭据失效、列表不存在等错误不重试,如实上抛。"""
    targets = parse_star_list_targets(star_list)
    if targets:
        merged: list[dict] = []
        seen: set[int] = set()
        for login, slug in targets:
            for item in await fetch_star_list(token, slug, login):
                rid = item["repo"]["id"]
                if rid not in seen:
                    seen.add(rid)
                    merged.append(item)
        return merged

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
