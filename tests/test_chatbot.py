from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from agents import assistant_agent
from auth.dependencies import get_current_active_user
from routers import chatbot
from schemas.chatbot import ChatMessage, ChatRequest


def test_chat_request_requires_a_user_message_last() -> None:
    with pytest.raises(ValidationError):
        ChatRequest(messages=[ChatMessage(role="assistant", content="Hello")])


def test_assistant_agent_registers_employee_attendance_and_leave_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}
    monkeypatch.setattr(assistant_agent, "get_llm", lambda **_: object())

    def fake_create_agent(*, model, tools, system_prompt):
        captured["model"] = model
        captured["tools"] = tools
        captured["system_prompt"] = system_prompt
        return "agent"

    monkeypatch.setattr(assistant_agent, "create_agent", fake_create_agent)

    result = assistant_agent.create_assistant_agent(Mock(), Mock())

    assert result == "agent"
    assert {tool.name for tool in captured["tools"]} == {
        "get_employees",
        "get_employee_count",
        "get_employee",
        "create_employee",
        "check_in",
        "check_out",
        "get_today_attendance",
        "get_attendance_history",
        "get_attendance_summary",
        "request_attendance_correction",
        "get_attendance_corrections",
        "create_wfh_request",
        "get_wfh_requests",
        "review_wfh_request",
        "review_attendance_correction",
        "create_leave_request",
        "get_my_leave_requests",
        "get_leave_requests",
        "get_employee_leave_balance",
        "get_leave_report",
        "get_my_leave_balance",
        "update_pending_leave_request",
        "cancel_leave_request",
        "review_leave_request",
    }
    assert captured["model"] is not None
    assert captured["system_prompt"] == assistant_agent.SYSTEM_PROMPT


def test_assistant_agent_returns_final_assistant_message() -> None:
    class FakeAgent:
        def invoke(self, _: dict, config: dict) -> dict:
            assert config == {
                "recursion_limit": 12,
                "run_name": "employee_management_assistant",
                "tags": ["employee-management", "chatbot"],
                "metadata": {
                    "application": "employee-management",
                    "agent": "employee_management_assistant",
                },
            }
            return {
                "messages": [
                    AIMessage(content="Intermediate", tool_calls=[{
                        "name": "get_employees",
                        "args": {},
                        "id": "tool-call-1",
                    }]),
                    AIMessage(content=" Employee found. "),
                ]
            }

    reply = assistant_agent.get_assistant_agent_reply(
        FakeAgent(),
        [ChatMessage(role="user", content="Find an employee")],
    )

    assert reply == "Employee found."


def test_chat_endpoint_requires_authentication() -> None:
    app = FastAPI()
    app.include_router(chatbot.router)

    response = TestClient(app).post(
        "/chatbot/chat",
        json={"messages": [{"role": "user", "content": "Hello"}]},
    )

    assert response.status_code == 401


def test_authenticated_chat_endpoint_returns_agent_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = FastAPI()
    app.include_router(chatbot.router)
    app.dependency_overrides[get_current_active_user] = lambda: Mock(id=1)
    app.dependency_overrides[chatbot.get_db] = lambda: object()
    monkeypatch.setattr(chatbot, "create_assistant_agent", lambda *_: object())
    monkeypatch.setattr(
        chatbot,
        "get_assistant_agent_reply",
        lambda *_, **__: "Hello!",
    )

    response = TestClient(app).post(
        "/chatbot/chat",
        headers={"Authorization": "Bearer test-token"},
        json={"messages": [{"role": "user", "content": "Hello"}]},
    )

    assert response.status_code == 200
    assert response.json() == {"reply": "Hello!"}
    assert "/chatbot/attendance" not in app.openapi()["paths"]


