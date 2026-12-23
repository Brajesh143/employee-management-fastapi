from httpx import HTTPError
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from ollama import ResponseError
from sqlalchemy.orm import Session

from core.cache import (
    clear_cache_namespace,
    get_cached_final_response,
    set_cached_final_response,
)
from agents.llm import get_llm
from models.employee import Employee
from schemas.chatbot import ChatMessage
from tools.AttendanceTool import AttendanceTool
from tools.EmployeeTool import EmployeeTool
from tools.LeaveTool import LeaveTool

SYSTEM_PROMPT = """
You are an Employee Management Assistant.

Use the employee, attendance, and leave tools to answer questions. Never
invent employee, attendance, or leave data, and report tool errors clearly.
Use employee search/count filters, attendance history and summary, and scoped
leave requests/reports when the user asks for information or totals.

Check in or check out only when the user explicitly asks you to do so.
Submit a leave request only when the user explicitly asks to apply for leave.
Create WFH requests only when explicitly asked. Approve or reject WFH,
attendance correction, or leave requests only when explicitly asked.
If any required leave details are missing, ask for them instead of guessing.
Use leave and attendance tools only for requests the user explicitly makes.
Attendance corrections are requests for review, not direct record changes.
For leave edits, cancellations, and reviews, confirm the request ID and action
with the user instead of guessing. For attendance summaries, ask for a date
range if one is not provided.

When asked to create an employee, prepare a preview, show the complete
details to the user, and ask them to confirm. Do not call the creation tool
with confirmed=true until the user confirms after seeing the preview. After
creation, provide the generated temporary password only once.
"""

READ_ONLY_TOOL_NAMES = {
    "get_employees",
    "get_employee_count",
    "get_employee",
    "get_today_attendance",
    "get_attendance_history",
    "get_attendance_summary",
    "get_attendance_corrections",
    "get_wfh_requests",
    "get_my_leave_requests",
    "get_leave_requests",
    "get_employee_leave_balance",
    "get_leave_report",
    "get_my_leave_balance",
}


class AssistantAgentProviderError(Exception):
    pass


def create_assistant_agent(db: Session, current_user: Employee):
    tools = [
        *EmployeeTool(db, current_user).as_tools(),
        *AttendanceTool(db, current_user).as_tools(),
        *LeaveTool(db, current_user).as_tools(),
    ]
    return create_agent(
        model=get_llm(cache_scope=current_user.id),
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
    )


def _result_used_only_read_tools(messages: list[object]) -> bool:
    for message in messages:
        if isinstance(message, AIMessage):
            if any(
                call.get("name") not in READ_ONLY_TOOL_NAMES
                for call in message.tool_calls
            ):
                return False
        elif isinstance(message, ToolMessage):
            if message.name not in READ_ONLY_TOOL_NAMES:
                return False
    return True


def get_assistant_agent_reply(
    agent,
    messages: list[ChatMessage],
    cache_scope: int | None = None,
) -> str:
    cache_messages = [message.model_dump(mode="json") for message in messages]
    if cache_scope is not None:
        cached_reply = get_cached_final_response(cache_scope, cache_messages)
        if cached_reply is not None:
            return cached_reply

    conversation = [
        HumanMessage(content=message.content)
        if message.role == "user"
        else AIMessage(content=message.content)
        for message in messages
    ]
    try:
        result = agent.invoke(
            {"messages": conversation},
            config={
                "recursion_limit": 12,
                "run_name": "employee_management_assistant",
                "tags": ["employee-management", "chatbot"],
                "metadata": {
                    "application": "employee-management",
                    "agent": "employee_management_assistant",
                },
            },
        )
    except (HTTPError, ResponseError, GraphRecursionError) as exc:
        raise AssistantAgentProviderError(
            "The assistant agent failed. Check that Ollama is running, the "
            "model is available, and the model supports tool calls."
        ) from exc

    result_messages = result.get("messages", [])
    only_read_tools = _result_used_only_read_tools(result_messages)
    if not only_read_tools:
        clear_cache_namespace("final_response")

    for message in reversed(result_messages):
        if (
            isinstance(message, AIMessage)
            and not message.tool_calls
            and isinstance(message.content, str)
            and message.content.strip()
        ):
            reply = message.content.strip()
            if cache_scope is not None and only_read_tools:
                set_cached_final_response(cache_scope, cache_messages, reply)
            return reply

    raise AssistantAgentProviderError("The assistant agent returned no text reply.")
