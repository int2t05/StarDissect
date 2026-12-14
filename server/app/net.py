# 外部请求的统一重试:网络抖动(TLS 被重置、连接超时)时退避重试,其他错误照常上抛
import asyncio
import logging

import httpx

logger = logging.getLogger("stardissect.net")

ATTEMPTS = 4      # 单个请求最多尝试几次
BACKOFF_SEC = 2.0  # 第 n 次失败后等 n × BACKOFF_SEC 秒


async def request(client: httpx.AsyncClient, method: str, url: str, **kwargs) -> httpx.Response:
    """带重试的 HTTP 请求:只重试传输层错误(连接被重置、超时、协议错误),HTTP 状态码错误不重试。"""
    last: Exception | None = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return await client.request(method, url, **kwargs)
        except httpx.TransportError as e:
            last = e
            if attempt < ATTEMPTS:
                wait = BACKOFF_SEC * attempt
                logger.warning("请求失败(第 %s 次,%ss 后重试)%s %s:%s", attempt, wait, method, url, type(e).__name__)
                await asyncio.sleep(wait)
    raise last
