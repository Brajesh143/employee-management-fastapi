import json
from datetime import date, datetime
from unittest.mock import Mock

import pytest
import tools.AttendanceTool as attendance_tool_module
from agents import attendance_agent
from models.attendence import Attendance
from tools.AttendanceTool import AttendanceTool


def test_attendance_agent_registers_attendance_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}
    monkeypatch.setattr(attendance_agent, "get_llm", lambda: object())

    def fake_create_agent(*, model, tools, system_prompt):
        captured["model"] = model
        captured["tools"] = tools
        captured["system_prompt"] = system_prompt
        return "agent"

    monkeypatch.setattr(attendance_agent, "create_agent", fake_create_agent)
    result = attendance_agent.create_attendance_agent(Mock(), Mock())

    assert result == "agent"
    assert {tool.name for tool in captured["tools"]} == {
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
    }


def test_check_in_tool_uses_attendance_service_for_signed_in_employee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    employee = Mock(id=7)
    record = Attendance(
        employee_id=7,
        attendance_date=date(2026, 11, 24),
        check_in=datetime(2026, 11, 24, 9),
    )
    check_in = Mock(return_value=record)
    db = Mock()
    monkeypatch.setattr(attendance_tool_module, "has_permission", lambda *_: True)
    monkeypatch.setattr(
        attendance_tool_module.attendance_service,
        "check_in",
        check_in,
    )
    tool = AttendanceTool(db, employee).as_tools()[0]

    result = json.loads(tool.invoke({"work_mode": "office"}))

    assert result["employee_id"] == 7
    check_in.assert_called_once_with(
        db,
        employee,
        work_mode="office",
        source="chatbot",
        notes=None,
    )


def test_request_attendance_correction_uses_current_employee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    employee = Mock(id=7)
    db = Mock()
    correction = Mock()
    create_correction = Mock(return_value=correction)
    monkeypatch.setattr(attendance_tool_module, "has_permission", lambda *_: True)
    monkeypatch.setattr(
        attendance_tool_module.attendance_service,
        "create_correction",
        create_correction,
    )
    monkeypatch.setattr(
        attendance_tool_module,
        "_correction_summary",
        lambda _: {"id": 13, "employee_id": 7, "status": "Pending"},
    )
    tools = {tool.name: tool for tool in AttendanceTool(db, employee).as_tools()}

    result = json.loads(
        tools["request_attendance_correction"].invoke(
            {
                "original_attendance_id": 31,
                "requested_check_in": "2026-11-25T09:00:00",
                "reason": "Forgot to check in",
            }
        )
    )

    assert result["status"] == "Pending"
    create_correction.assert_called_once()
    assert create_correction.call_args.args == (db, employee)
    assert create_correction.call_args.kwargs["original_attendance_id"] == 31


def test_create_wfh_request_uses_current_employee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    employee = Mock(id=7)
    db = Mock()
    request = Mock()
    create_request = Mock(return_value=request)
    monkeypatch.setattr(attendance_tool_module, "has_permission", lambda *_: True)
    monkeypatch.setattr(
        attendance_tool_module.attendance_service,
        "create_wfh_request",
        create_request,
    )
    monkeypatch.setattr(
        attendance_tool_module,
        "_wfh_request_summary",
        lambda _: {"id": 13, "employee_id": 7, "status": "Pending"},
    )
    tools = {tool.name: tool for tool in AttendanceTool(db, employee).as_tools()}

    result = json.loads(
        tools["create_wfh_request"].invoke(
            {
                "request_date": "2026-12-20",
                "reason": "Home maintenance",
            }
        )
    )

    assert result["status"] == "Pending"
    create_request.assert_called_once_with(
        db,
        employee,
        request_date=date(2026, 12, 20),
        reason="Home maintenance",
    )
