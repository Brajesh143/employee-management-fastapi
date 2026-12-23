from langchain_ollama import ChatOllama

from core.cache import RedisChatModelCache

DEFAULT_MODEL = "qwen3:1.7b"

class LLMConfigurationError(Exception):
    pass


def get_llm(cache_scope: int | str | None = None) -> ChatOllama:
    return ChatOllama(
        model=DEFAULT_MODEL,
        temperature=0,
        cache=(
            RedisChatModelCache(scope=str(cache_scope))
            if cache_scope is not None
            else None
        ),
    )


