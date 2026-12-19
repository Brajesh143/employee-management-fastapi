import json
from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException, status
from langchain.tools import tool
from langchain_core.tools import BaseTool
from pydantic import Field
from sqlalchemy.orm import Session

from auth.permissions import (
    can_access_employee,
    employee_scope_query,
    has_permission,
)
from crud import leave as leave_crud
from models.employee import Employee
from models.leave import Leave
from schemas.leave import LeaveCreate, LeaveStatus, LeaveType, LeaveUpdate


class LeaveTool:
    def __init__(self, db: Session, current_user: Employee):
        self.db = db
        self.current_user = current_user

    def as_tools(self) -> list[BaseTool]:
        @tool(
            "create_leave_request",
            description=(
                "Submit a leave request for the signed-in employee. Use only "
                "when they explicitly ask to apply for leave, and collect the "
                "leave type, start date, end date, and reason. Requests are "
                "submitted as pending approval."
            ),
        )
        def create_leave_request(
            leave_type: LeaveType,
            start_date: date,
            end_date: date,
            reason: Annotated[str, Field(min_length=3, max_length=2000)],
        ) -> str:
            """Submit a leave request for the authenticated employee."""
            if not has_permission(self.db, self.current_user, "leave:create"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to create leave requests.",
                )

            leave_data = LeaveCreate(
                leave_type=leave_type,
                start_date=start_date,
                end_date=end_date,
                reason=reason,
            )
            leave = leave_crud.create_leave(
                self.db,
                leave_data,
                employee=self.current_user,
                actor_id=self.current_user.id,
            )
            return json.dumps(
                {
                    "message": "Leave request submitted for approval.",
                    "leave": leave_crud.leave_snapshot(leave),
                },
                default=str,
            )

        @tool(
            "get_my_leave_requests",
            description=(
                "List leave requests belonging to the signed-in employee, "
                "optionally filtered by status."
            ),
        )
        def get_my_leave_requests(
            status_filter: LeaveStatus | None = None,
            limit: Annotated[int, Field(ge=1, le=100)] = 50,
        ) -> str:
            """Return the signed-in employee's leave requests."""
            if not has_permission(self.db, self.current_user, "leave:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view leave requests.",
                )

            leaves = leave_crud.get_my_leaves(self.db, self.current_user.id)
            if status_filter is not None:
                leaves = [
                    leave for leave in leaves if leave.status == status_filter
                ]
            return json.dumps(
                [leave_crud.leave_snapshot(leave) for leave in leaves[:limit]],
                default=str,
            )

        @tool(
            "get_leave_requests",
            description=(
                "List leave requests visible to the signed-in user (own, "
                "reporting team, or organization according to access scope). "
                "Optionally filter by employee ID, status, leave type, and "
                "overlapping date range."
            ),
        )
        def get_leave_requests(
            employee_id: Annotated[int | None, Field(ge=1)] = None,
            status_filter: LeaveStatus | None = None,
            leave_type: LeaveType | None = None,
            start_date: date | None = None,
            end_date: date | None = None,
            limit: Annotated[int, Field(ge=1, le=100)] = 50,
        ) -> str:
            """Return leave requests in the caller's access scope."""
            if not has_permission(self.db, self.current_user, "leave:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view leave requests.",
                )
            if (
                start_date is not None
                and end_date is not None
                and start_date > end_date
            ):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="start_date must be on or before end_date.",
                )

            query = employee_scope_query(
                self.db,
                self.current_user,
                self.db.query(Leave),
                Leave.employee_id,
            )
            if employee_id is not None:
                query = query.filter(Leave.employee_id == employee_id)
            if status_filter is not None:
                query = query.filter(Leave.status == status_filter)
            if leave_type is not None:
                query = query.filter(Leave.leave_type == leave_type)
            if start_date is not None:
                query = query.filter(Leave.end_date >= start_date)
            if end_date is not None:
                query = query.filter(Leave.start_date <= end_date)

            leaves = (
                query.order_by(Leave.start_date.desc(), Leave.id.desc())
                .limit(limit)
                .all()
            )
            return json.dumps(
                [leave_crud.leave_snapshot(leave) for leave in leaves],
                default=str,
            )

        @tool(
            "get_employee_leave_balance",
            description=(
                "Get the leave balance for an employee the signed-in user is "
                "authorized to view. Use the employee ID."
            ),
        )
        def get_employee_leave_balance(
            employee_id: Annotated[int, Field(ge=1)],
        ) -> str:
            """Return an accessible employee's leave balance."""
            if not has_permission(self.db, self.current_user, "leave:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view leave balance.",
                )
            if not can_access_employee(self.db, self.current_user, employee_id):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Leave balance not found.",
                )
            employee = (
                self.db.query(Employee)
                .filter(Employee.id == employee_id)
                .first()
            )
            if employee is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Leave balance not found.",
                )
            return json.dumps(
                {
                    "employee_id": employee.id,
                    "leave_balance": employee.leave_balance,
                }
            )

        @tool(
            "get_leave_report",
            description=(
                "Summarize leave requests over an inclusive date range, "
                "including request and day totals. Results follow the signed-in "
                "user's employee access scope and may be filtered by status "
                "or leave type."
            ),
        )
        def get_leave_report(
            start_date: date,
            end_date: date,
            status_filter: LeaveStatus | None = None,
            leave_type: LeaveType | None = None,
        ) -> str:
            """Return a scoped summary of leave requests in a date range."""
            if not (
                has_permission(self.db, self.current_user, "report:read")
                or has_permission(self.db, self.current_user, "report:team:read")
            ) or not has_permission(self.db, self.current_user, "leave:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view leave reports.",
                )
            if start_date > end_date:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="start_date must be on or before end_date.",
                )

            query = employee_scope_query(
                self.db,
                self.current_user,
                self.db.query(Leave),
                Leave.employee_id,
            )
            report = leave_crud.build_leave_report(
                self.db,
                query,
                start_date=start_date,
                end_date=end_date,
                leave_status=status_filter,
                leave_type=leave_type,
            )
            report["leaves"] = [
                leave_crud.leave_snapshot(leave) for leave in report["leaves"]
            ]
            return json.dumps(report, default=str)

        @tool(
            "get_my_leave_balance",
            description="Get the signed-in employee's available leave balance.",
        )
        def get_my_leave_balance() -> str:
            """Return the signed-in employee's leave balance."""
            if not has_permission(self.db, self.current_user, "leave:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view leave balance.",
                )
            return json.dumps(
                {
                    "employee_id": self.current_user.id,
                    "leave_balance": self.current_user.leave_balance,
                }
            )

        @tool(
            "update_pending_leave_request",
            description=(
                "Update fields on an accessible pending leave request. "
                "Provide the leave request ID and at least one field to change."
            ),
        )
        def update_pending_leave_request(
            leave_id: Annotated[int, Field(ge=1)],
            leave_type: LeaveType | None = None,
            start_date: date | None = None,
            end_date: date | None = None,
            reason: Annotated[str | None, Field(min_length=3, max_length=2000)] = None,
        ) -> str:
            """Update an accessible pending leave request."""
            if not has_permission(self.db, self.current_user, "leave:update"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to update leave requests.",
                )
            leave = employee_scope_query(
                self.db,
                self.current_user,
                self.db.query(Leave),
                Leave.employee_id,
            ).filter(Leave.id == leave_id).first()
            if leave is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Leave not found.",
                )

            update_data = {
                key: value
                for key, value in {
                    "leave_type": leave_type,
                    "start_date": start_date,
                    "end_date": end_date,
                    "reason": reason,
                }.items()
                if value is not None
            }
            leave_update = LeaveUpdate(**update_data)
            updated_leave = leave_crud.update_leave(
                self.db,
                leave_id,
                leave_update,
                actor_id=self.current_user.id,
            )
            if updated_leave is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Leave not found.",
                )
            return json.dumps(
                leave_crud.leave_snapshot(updated_leave),
                default=str,
            )

        @tool(
            "cancel_leave_request",
            description=(
                "Cancel an accessible pending or future approved leave request. "
                "The signed-in employee can cancel their own request; cancelling "
                "another employee's request requires HR leave-balance permission."
            ),
        )
        def cancel_leave_request(
            leave_id: Annotated[int, Field(ge=1)],
            reason: Annotated[str | None, Field(max_length=2000)] = None,
        ) -> str:
            """Cancel a leave request if the caller is authorized."""
            if not has_permission(self.db, self.current_user, "leave:cancel"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to cancel leave requests.",
                )
            leave = leave_crud.get_leave(self.db, leave_id)
            if leave is None or not can_access_employee(
                self.db,
                self.current_user,
                leave.employee_id,
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Leave not found.",
                )
            if (
                leave.employee_id != self.current_user.id
                and not has_permission(
                    self.db,
                    self.current_user,
                    "leave:balance:manage",
                )
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Leave not found.",
                )

            cancelled_leave = leave_crud.cancel_leave(
                self.db,
                leave,
                actor_id=self.current_user.id,
                reason=reason,
            )
            return json.dumps(
                leave_crud.leave_snapshot(cancelled_leave),
                default=str,
            )

        @tool(
            "review_leave_request",
            description=(
                "Approve or reject an accessible employee's pending leave "
                "request. Only the assigned manager can complete manager review; "
                "HR approval is required for the HR stage."
            ),
        )
        def review_leave_request(
            leave_id: Annotated[int, Field(ge=1)],
            decision: Literal["approved", "rejected"],
        ) -> str:
            """Review an accessible employee's leave request."""
            if not has_permission(self.db, self.current_user, "leave:approve"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to review leave requests.",
                )
            leave = leave_crud.get_leave(self.db, leave_id)
            if (
                leave is None
                or leave.employee_id == self.current_user.id
                or not can_access_employee(
                    self.db,
                    self.current_user,
                    leave.employee_id,
                    include_self=False,
                )
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Leave not found.",
                )

            result = leave_crud.approve_leave(
                self.db,
                leave_id,
                decision,
                self.current_user,
            )
            return json.dumps(
                {
                    "message": result["message"],
                    "leave": leave_crud.leave_snapshot(result["leave"]),
                    "remaining_leave_balance": result["remaining_leave_balance"],
                },
                default=str,
            )

        return [
            create_leave_request,
            get_my_leave_requests,
            get_leave_requests,
            get_employee_leave_balance,
            get_leave_report,
            get_my_leave_balance,
            update_pending_leave_request,
            cancel_leave_request,
            review_leave_request,
        ]
