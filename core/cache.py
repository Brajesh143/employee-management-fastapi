import hashlib
import json
import logging
import os
from collections.abc import Callable
from functools import wraps
from typing import Any

from langchain_core.caches import BaseCache
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, Generation
from redis import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

EMPLOYEE_TOOL_CACHE_TTL_SECONDS = 30
LLM_RESPONSE_CACHE_TTL_SECONDS = 3600
FINAL_RESPONSE_CACHE_TTL_SECONDS = 30

_redis_client: Redis | None = None


def _get_redis_client() -> Redis | None:
    global _redis_client
    if _redis_client is None:
        try:
            _redis_client = Redis.from_url(
                os.getenv("REDIS_URL", "redis://localhost:6379/0"),
                decode_responses=True,
                socket_connect_timeout=0.25,
                socket_timeout=0.25,
            )
        except (RedisError, ValueError) as exc:
            logger.warning("Redis cache configuration is invalid: %s", exc)
            return None
    return _redis_client


def _cache_key(namespace: str, parts: Any) -> str:
    serialized = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return f"employee-management:{namespace}:{digest}"


def get_cached_text(namespace: str, parts: Any) -> str | None:
    client = _get_redis_client()
    if client is None:
        return None
    try:
        return client.get(_cache_key(namespace, parts))
    except RedisError as exc:
        logger.warning("Redis cache read failed for %s: %s", namespace, exc)
        return None


def set_cached_text(
    namespace: str,
    parts: Any,
    value: str,
    ttl_seconds: int,
) -> None:
    client = _get_redis_client()
    if client is None:
        return
    try:
        client.set(
            _cache_key(namespace, parts),
            value,
            ex=ttl_seconds,
        )
    except RedisError as exc:
        logger.warning("Redis cache write failed for %s: %s", namespace, exc)


def clear_cache_namespace(namespace: str) -> None:
    client = _get_redis_client()
    if client is None:
        return
    try:
        for key in client.scan_iter(match=f"employee-management:{namespace}:*"):
            client.delete(key)
    except RedisError as exc:
        logger.warning("Redis cache invalidation failed for %s: %s", namespace, exc)


def cache_tool_result(
    *,
    tool_name: str,
    scope_provider: Callable[[], dict[str, Any]],
) -> Callable[[Callable[..., str]], Callable[..., str]]:
    def decorate(function: Callable[..., str]) -> Callable[..., str]:
        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> str:
            scope = scope_provider()
            key_parts = {
                "scope": scope,
                "tool": tool_name,
                "arguments": kwargs,
            }
            cached = get_cached_text("employee_tool", key_parts)
            if cached is not None:
                return cached

            result = function(*args, **kwargs)
            set_cached_text(
                "employee_tool",
                key_parts,
                result,
                EMPLOYEE_TOOL_CACHE_TTL_SECONDS,
            )
            return result

        return wrapped

    return decorate


class RedisChatModelCache(BaseCache):
    def __init__(self, scope: str):
        self.scope = scope

    def _key_parts(self, prompt: str, llm_string: str) -> dict[str, str]:
        return {
            "scope": self.scope,
            "prompt": prompt,
            "llm": llm_string,
        }

    def lookup(self, prompt: str, llm_string: str) -> list[Generation] | None:
        cached = get_cached_text(
            "llm_response",
            self._key_parts(prompt, llm_string),
        )
        if cached is None:
            return None
        try:
            serialized_generations = json.loads(cached)
            generations = [
                ChatGeneration(
                    text=generation["text"],
                    generation_info=generation["generation_info"],
                    message=AIMessage.model_validate(generation["message"]),
                )
                for generation in serialized_generations
            ]
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Redis LLM cache entry could not be decoded: %s", exc)
            return None
        if not isinstance(generations, list) or not generations or not all(
            isinstance(generation, ChatGeneration)
            and isinstance(generation.message, AIMessage)
            and not generation.message.tool_calls
            and not generation.message.invalid_tool_calls
            for generation in generations
        ):
            logger.warning("Redis LLM cache entry has an unexpected response shape.")
            return None
        return generations

    def update(
        self,
        prompt: str,
        llm_string: str,
        return_val: list[Generation],
    ) -> None:
        if not return_val or not all(
            isinstance(generation, ChatGeneration)
            and isinstance(generation.message, AIMessage)
            and not generation.message.tool_calls
            and not generation.message.invalid_tool_calls
            for generation in return_val
        ):
            return
        try:
            serialized = json.dumps(
                [
                    {
                        "text": generation.text,
                        "generation_info": generation.generation_info,
                        "message": generation.message.model_dump(mode="json"),
                    }
                    for generation in return_val
                ],
                default=str,
            )
        except (TypeError, ValueError) as exc:
            logger.warning("LLM response could not be serialized for Redis: %s", exc)
            return
        set_cached_text(
            "llm_response",
            self._key_parts(prompt, llm_string),
            serialized,
            LLM_RESPONSE_CACHE_TTL_SECONDS,
        )

    def clear(self, **_: Any) -> None:
        clear_cache_namespace("llm_response")


def get_cached_final_response(
    user_id: int,
    messages: list[dict[str, str]],
) -> str | None:
    return get_cached_text(
        "final_response",
        {"user_id": user_id, "messages": messages},
    )


def set_cached_final_response(
    user_id: int,
    messages: list[dict[str, str]],
    reply: str,
) -> None:
    set_cached_text(
        "final_response",
        {"user_id": user_id, "messages": messages},
        reply,
        FINAL_RESPONSE_CACHE_TTL_SECONDS,
    )
