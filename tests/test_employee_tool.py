import json
from datetime import date
from unittest.mock import Mock

import pytest

import tools.EmployeeTool as employee_tool_module
from models.employee import Employee
from tools.EmployeeTool import EmployeeTool, _employee_summary


def test_employee_summary_includes_employee_fields_except_password_hash() -> None:
    employee = Employee(
        employee_code="EMP001",
        first_name="Ada",
        last_name="Lovelace",
        email="ada@example.com",
        salary=125000,
        joining_date=date(2020, 1, 1),
        password_hash="must-not-be-returned",
    )

    summary = _employee_summary(employee)
    serialized_summary = json.dumps(summary, default=str)

    assert set(Employee.__table__.columns.keys()) - {"password_hash"} <= summary.keys()
    assert summary["salary"] == 125000
    assert summary["joining_date"] == date(2020, 1, 1)
    assert "password_hash" not in summary
    assert "must-not-be-returned" not in serialized_summary


def test_employee_count_respects_search_and_access_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Mock()
    employee = Mock(id=7)
    query = Mock()
    query.count.return_value = 4
    employee_query = Mock(return_value=query)
    scope_query = Mock(return_value=query)
    monkeypatch.setattr(employee_tool_module, "has_permission", lambda *_: True)
    monkeypatch.setattr(
        employee_tool_module.employee_crud,
        "employee_query",
        employee_query,
    )
    monkeypatch.setattr(employee_tool_module, "employee_scope_query", scope_query)
    tool = EmployeeTool(db, employee).get_employee_count_tool()

    result = json.loads(
        tool.invoke(
            {
                "search": "Ada",
                "is_active": True,
            }
        )
    )

    assert result == {"count": 4}
    employee_query.assert_called_once_with(
        db,
        q="Ada",
        department_id=None,
        designation_id=None,
        role_id=None,
        reporting_manager_id=None,
        is_active=True,
        status=None,
        joining_date_from=None,
        joining_date_to=None,
    )
    scope_query.assert_called_once_with(
        db,
        employee,
        query,
        Employee.id,
    )
