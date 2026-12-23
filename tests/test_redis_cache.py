from typing import Any
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration

import core.cache as cache_module
import tools.EmployeeTool as employee_tool_module
from agents.assistant_agent import get_assistant_agent_reply
from schemas.chatbot import ChatMessage
from tools.EmployeeTool import EmployeeTool


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str, ex: int) -> None:
        assert ex > 0
        self.values[key] = value

    def scan_iter(self, match: str):
        prefix = match.removesuffix("*")
        return (key for key in list(self.values) if key.startswith(prefix))

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


def test_employee_tool_results_are_cached_per_user_and_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_redis = FakeRedis()
    monkeypatch.setattr(cache_module, "_get_redis_client", lambda: fake_redis)
    permission_check = Mock(return_value=True)
    monkeypatch.setattr(employee_tool_module, "has_permission", permission_check)

    db = Mock()
    query = Mock()
    query.count.return_value = 4
    employee_query = Mock(return_value=query)
    monkeypatch.setattr(
        employee_tool_module.employee_crud,
        "employee_query",
        employee_query,
    )
    monkeypatch.setattr(
        employee_tool_module,
        "employee_scope_query",
        Mock(return_value=query),
    )

    count_tool = EmployeeTool(db, Mock(id=7)).get_employee_count_tool()
    assert count_tool.invoke({"search": "Ada"}) == '{"count": 4}'
    assert count_tool.invoke({"search": "Ada"}) == '{"count": 4}'

    assert employee_query.call_count == 1
    assert query.count.call_count == 1
    assert permission_check.call_count == 6

    other_user_tool = EmployeeTool(db, Mock(id=8)).get_employee_count_tool()
    other_user_tool.invoke({"search": "Ada"})
    assert employee_query.call_count == 2


def test_llm_cache_skips_tool_calls_and_caches_text_only_generations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_redis = FakeRedis()
    monkeypatch.setattr(cache_module, "_get_redis_client", lambda: fake_redis)
    model_cache = cache_module.RedisChatModelCache(scope="user-7")
    tool_call_generation = ChatGeneration(
        message=AIMessage(
            content="",
            tool_calls=[
                {"name": "create_employee", "args": {}, "id": "call-1"}
            ],
        )
    )
    model_cache.update("prompt", "model", [tool_call_generation])
    assert fake_redis.values == {}

    text_generation = ChatGeneration(message=AIMessage(content="Hello"))
    model_cache.update("prompt", "model", [text_generation])
    cached = model_cache.lookup("prompt", "model")

    assert cached is not None
    assert cached[0].message.content == "Hello"


@pytest.mark.parametrize(
    ("tool_name", "should_cache"),
    [("get_employee", True), ("create_employee", False)],
)
def test_final_response_cache_only_replays_read_only_tool_turns(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    should_cache: bool,
) -> None:
    fake_redis = FakeRedis()
    monkeypatch.setattr(cache_module, "_get_redis_client", lambda: fake_redis)

    class FakeAgent:
        calls = 0

        def invoke(self, _: Any, config: dict[str, Any]) -> dict[str, list[AIMessage]]:
            assert config["recursion_limit"] == 12
            self.calls += 1
            return {
                "messages": [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {"name": tool_name, "args": {}, "id": "call-1"}
                        ],
                    ),
                    AIMessage(content="Result"),
                ]
            }

    messages = [ChatMessage(role="user", content="Show employee")]
    agent = FakeAgent()

    assert get_assistant_agent_reply(agent, messages, cache_scope=7) == "Result"
    assert get_assistant_agent_reply(agent, messages, cache_scope=7) == "Result"
    assert agent.calls == (1 if should_cache else 2)


def test_mutating_tool_turn_invalidates_cached_final_responses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_redis = FakeRedis()
    monkeypatch.setattr(cache_module, "_get_redis_client", lambda: fake_redis)

    class FakeAgent:
        def __init__(self, tool_name: str):
            self.tool_name = tool_name
            self.calls = 0

        def invoke(self, _: Any, config: dict[str, Any]) -> dict[str, list[AIMessage]]:
            assert config["recursion_limit"] == 12
            self.calls += 1
            return {
                "messages": [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": self.tool_name,
                                "args": {},
                                "id": f"call-{self.calls}",
                            }
                        ],
                    ),
                    AIMessage(content="Result"),
                ]
            }

    read_agent = FakeAgent("get_employee")
    write_agent = FakeAgent("create_employee")
    read_messages = [ChatMessage(role="user", content="Show employee")]
    write_messages = [ChatMessage(role="user", content="Create employee")]

    get_assistant_agent_reply(read_agent, read_messages, cache_scope=7)
    assert read_agent.calls == 1

    get_assistant_agent_reply(write_agent, write_messages, cache_scope=7)
    get_assistant_agent_reply(read_agent, read_messages, cache_scope=7)

    assert read_agent.calls == 2
