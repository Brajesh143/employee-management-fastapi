import json
from datetime import date
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

import tools.LeaveTool as leave_tool_module
from tools.LeaveTool import LeaveTool


def test_leave_tools_register_all_selected_actions() -> None:
    tools = LeaveTool(Mock(), Mock(id=7)).as_tools()

    assert {tool.name for tool in tools} == {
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


def test_create_leave_request_uses_signed_in_employee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    employee = Mock(id=7)
    db = Mock()
    leave = Mock()
    leave_snapshot = {
        "id": 11,
        "employee_id": 7,
        "leave_type": "Casual",
        "status": "Pending",
    }
    create_leave = Mock(return_value=leave)
    monkeypatch.setattr(leave_tool_module, "has_permission", lambda *_: True)
    monkeypatch.setattr(leave_tool_module.leave_crud, "create_leave", create_leave)
    monkeypatch.setattr(
        leave_tool_module.leave_crud,
        "leave_snapshot",
        lambda _: leave_snapshot,
    )
    tool = LeaveTool(db, employee).as_tools()[0]

    result = json.loads(
        tool.invoke(
            {
                "leave_type": "Casual",
                "start_date": "2026-12-01",
                "end_date": "2026-12-02",
                "reason": "Family commitment",
            }
        )
    )

    assert result["leave"] == leave_snapshot
    arguments = create_leave.call_args
    assert arguments.args[0] is db
    assert arguments.args[1].leave_type == "Casual"
    assert arguments.args[1].start_date == date(2026, 12, 1)
    assert arguments.args[1].end_date == date(2026, 12, 2)
    assert arguments.kwargs == {"employee": employee, "actor_id": 7}


def test_create_leave_request_requires_leave_create_permission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(leave_tool_module, "has_permission", lambda *_: False)
    tool = LeaveTool(Mock(), Mock(id=7)).as_tools()[0]

    with pytest.raises(HTTPException) as error:
        tool.invoke(
            {
                "leave_type": "Casual",
                "start_date": "2026-12-01",
                "end_date": "2026-12-02",
                "reason": "Family commitment",
            }
        )

    assert error.value.status_code == 403


def test_get_my_leave_balance_returns_signed_in_employee_balance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(leave_tool_module, "has_permission", lambda *_: True)
    tool = next(
        tool
        for tool in LeaveTool(Mock(), Mock(id=7, leave_balance=12)).as_tools()
        if tool.name == "get_my_leave_balance"
    )

    assert json.loads(tool.invoke({})) == {
        "employee_id": 7,
        "leave_balance": 12,
    }


def test_update_pending_leave_uses_authorized_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Mock()
    employee = Mock(id=7)
    query = Mock()
    query.filter.return_value = query
    query.first.return_value = Mock()
    updated_leave = Mock()
    monkeypatch.setattr(leave_tool_module, "has_permission", lambda *_: True)
    monkeypatch.setattr(
        leave_tool_module,
        "employee_scope_query",
        lambda *_: query,
    )
    update_leave = Mock(return_value=updated_leave)
    monkeypatch.setattr(leave_tool_module.leave_crud, "update_leave", update_leave)
    monkeypatch.setattr(
        leave_tool_module.leave_crud,
        "leave_snapshot",
        lambda _: {"id": 9, "status": "Pending"},
    )
    tool = next(
        tool
        for tool in LeaveTool(db, employee).as_tools()
        if tool.name == "update_pending_leave_request"
    )

    result = json.loads(
        tool.invoke(
            {
                "leave_id": 9,
                "reason": "Updated reason",
            }
        )
    )

    assert result["id"] == 9
    update_leave.assert_called_once()
    assert update_leave.call_args.args[:2] == (db, 9)
    assert update_leave.call_args.args[2].reason == "Updated reason"
    assert update_leave.call_args.kwargs["actor_id"] == 7


def test_get_leave_report_returns_scoped_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Mock()
    query = Mock()
    employee = Mock(id=7)
    report = {
        "from_date": date(2026, 12, 1),
        "to_date": date(2026, 12, 31),
        "totals": {"requests": 2, "requested_days": 4},
        "leaves": [],
    }
    build_report = Mock(return_value=report)
    monkeypatch.setattr(leave_tool_module, "has_permission", lambda *_: True)
    monkeypatch.setattr(
        leave_tool_module,
        "employee_scope_query",
        lambda *_: query,
    )
    monkeypatch.setattr(
        leave_tool_module.leave_crud,
        "build_leave_report",
        build_report,
    )
    tool = next(
        tool
        for tool in LeaveTool(db, employee).as_tools()
        if tool.name == "get_leave_report"
    )

    result = json.loads(
        tool.invoke(
            {
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "status_filter": "Pending",
            }
        )
    )

    assert result["totals"] == {"requests": 2, "requested_days": 4}
    build_report.assert_called_once_with(
        db,
        query,
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 31),
        leave_status="Pending",
        leave_type=None,
    )
