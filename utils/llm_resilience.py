"""
LLM 连接与可用性：重试退避、可重试错误判断、健康检查
"""
import asyncio
import logging
from typing import TypeVar, Callable, Awaitable, Tuple

from .circuit_breaker import CircuitOpenError
from .llm_response import extract_llm_text

logger = logging.getLogger(__name__)

T = TypeVar("T")


def is_retriable_error(exc: BaseException) -> bool:
    """
    判断是否为可重试错误（网络/超时/限流/5xx）。
    """
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return True
    msg = str(exc).lower()
    if "429" in msg or "rate limit" in msg or "too many requests" in msg:
        return True
    if "500" in msg or "502" in msg or "503" in msg or "504" in msg:
        return True
    if "timeout" in msg or "timed out" in msg:
        return True
    return False


async def retry_with_backoff(
    coro_factory: Callable[[], Awaitable[T]],
    max_retries: int = 3,
    base_delay_sec: float = 1.0,
    max_delay_sec: float = 30.0,
    jitter: bool = True,
) -> T:
    """
    对异步调用进行重试，使用指数退避（可选抖动）。

    Args:
        coro_factory: 无参可调用，每次返回新的协程（避免重复使用已 consumed 的 generator）
        max_retries: 最大重试次数（不含首次），即最多调用 1 + max_retries 次
        base_delay_sec: 首次退避基数（秒）
        max_delay_sec: 退避上限（秒）
        jitter: 是否在退避时间上加随机抖动

    Returns:
        协程的返回值

    Raises:
        最后一次尝试的异常（若全部失败）
    """
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            return await coro_factory()
        except CircuitOpenError:
            raise
        except Exception as e:
            last_exc = e
            from utils.llm_errors import describe
            if attempt == max_retries or not is_retriable_error(e):
                raise
            delay = min(base_delay_sec * (2 ** attempt), max_delay_sec)
            if jitter:
                import random
                delay = delay * (0.5 + random.random())
            logger.warning(
                "LLM call failed (attempt %d/%d), retry in %.1fs: %s",
                attempt + 1, max_retries + 1, delay, describe(e),
            )
            await asyncio.sleep(delay)
    raise last_exc


async def run_health_check(
    base_url: str,
    api_key: str,
    model_name: str,
    timeout_sec: float = 10.0,
) -> Tuple[bool, str]:
    """
    对 LLM 服务做一次最小化健康检查（发一条极简请求）。

    Returns:
        (success, message)
    """
    try:
        from agentscope.model import OpenAIChatModel  # noqa: F401  可用性探测，ImportError 走下方分支
    except ImportError:
        return False, "AgentScope not installed"

    try:
        from utils.as_compat import as_messages, build_chat_model

        model = build_chat_model({
            "model_name": model_name,
            "api_key": api_key,
            "base_url": base_url,
            "generate_kwargs": {
                "temperature": 0,
                "max_tokens": 5,
            },
            "client_kwargs": {"timeout": timeout_sec},
        })
        messages = as_messages([{ "role": "user", "content": "1" }])
        response = await model(messages)
        text = extract_llm_text(response)
        if text is not None and len(str(text)) >= 0:
            return True, "ok"
        return True, "ok (no content)"
    except Exception as e:
        return False, str(e)
