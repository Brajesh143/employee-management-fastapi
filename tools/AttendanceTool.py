import json
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import HTTPException, status
from langchain.tools import tool
from langchain_core.tools import BaseTool
from pydantic import Field
from sqlalchemy.orm import Session

from auth.permissions import employee_scope_query, has_permission
from models.attendance_correction import AttendanceCorrection
from models.attendence import Attendance
from models.employee import Employee
from models.wfh_request import WfhRequest
from schemas.attendence import CorrectionCreate
from services import attendance as attendance_service


def _attendance_summary(attendance: Attendance) -> dict[str, Any]:
    return {
        column.key: getattr(attendance, column.key)
        for column in Attendance.__table__.columns
    }


def _wfh_request_summary(request: WfhRequest) -> dict[str, Any]:
    return {
        column.key: getattr(request, column.key)
        for column in WfhRequest.__table__.columns
    }


class AttendanceTool:
    def __init__(self, db: Session, current_user: Employee):
        self.db = db
        self.current_user = current_user

    def as_tools(self) -> list[BaseTool]:
        @tool(
            "check_in",
            description=(
                "Record the signed-in employee's check-in for today. "
                "Use only when the user explicitly asks to check in. "
                "WFH check-in requires an approved WFH request or an enabled policy."
            ),
        )
        def check_in(
            work_mode: Literal["office", "wfh"] = "office",
            notes: Annotated[str | None, Field(max_length=500)] = None,
        ) -> str:
            """Record a check-in for the authenticated employee."""
            if not has_permission(self.db, self.current_user, "attendance:create"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to record attendance.",
                )

            record = attendance_service.check_in(
                self.db,
                self.current_user,
                work_mode=work_mode,
                source="chatbot",
                notes=notes,
            )
            return json.dumps(_attendance_summary(record), default=str)

        @tool(
            "check_out",
            description=(
                "Record the signed-in employee's check-out for today. "
                "Use only when the user explicitly asks to check out."
            ),
        )
        def check_out(
            notes: Annotated[str | None, Field(max_length=500)] = None,
        ) -> str:
            """Record a check-out for the authenticated employee."""
            if not has_permission(self.db, self.current_user, "attendance:create"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to record attendance.",
                )

            record = attendance_service.check_out(
                self.db,
                self.current_user,
                notes=notes,
            )
            return json.dumps(_attendance_summary(record), default=str)

        @tool(
            "get_today_attendance",
            description="Get the signed-in employee's attendance record for today.",
        )
        def get_today_attendance() -> str:
            """Return today's attendance record, if one exists."""
            if not has_permission(self.db, self.current_user, "attendance:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view attendance.",
                )

            today = attendance_service.current_datetime().date()
            record = (
                self.db.query(Attendance)
                .filter(
                    Attendance.employee_id == self.current_user.id,
                    Attendance.attendance_date == today,
                )
                .first()
            )
            return json.dumps(
                _attendance_summary(record) if record is not None else None,
                default=str,
            )

        @tool(
            "get_attendance_history",
            description=(
                "Get attendance records visible to the signed-in employee. "
                "Defaults to the signed-in employee; other employee IDs are "
                "restricted by their attendance access scope."
            ),
        )
        def get_attendance_history(
            start_date: date | None = None,
            end_date: date | None = None,
            employee_id: Annotated[int | None, Field(ge=1)] = None,
            limit: Annotated[int, Field(ge=1, le=100)] = 50,
        ) -> str:
            """Return visible attendance records within an optional date range."""
            if not has_permission(self.db, self.current_user, "attendance:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view attendance.",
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
                self.db.query(Attendance),
                Attendance.employee_id,
            )
            query = query.filter(
                Attendance.employee_id
                == (employee_id if employee_id is not None else self.current_user.id)
            )
            if start_date is not None:
                query = query.filter(Attendance.attendance_date >= start_date)
            if end_date is not None:
                query = query.filter(Attendance.attendance_date <= end_date)

            records = (
                query.order_by(Attendance.attendance_date.desc())
                .limit(limit)
                .all()
            )
            return json.dumps(
                [_attendance_summary(record) for record in records],
                default=str,
            )

        @tool(
            "get_attendance_summary",
            description=(
                "Get attendance totals and working-day summary for an inclusive "
                "date range. Results follow the signed-in employee's access scope."
            ),
        )
        def get_attendance_summary(
            start_date: date,
            end_date: date,
        ) -> str:
            """Return an attendance summary for the requested date range."""
            if not has_permission(self.db, self.current_user, "attendance:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view attendance.",
                )
            if start_date > end_date:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="start_date must be on or before end_date.",
                )

            report = attendance_service.build_attendance_report(
                self.db,
                self.current_user,
                start=start_date,
                end=end_date,
            )
            return json.dumps(report, default=str)

        @tool(
            "request_attendance_correction",
            description=(
                "Request a correction to the signed-in employee's attendance "
                "record. Supply the record ID, a reason, and at least one "
                "corrected check-in, check-out, or work mode. A reviewer must "
                "approve the request before the record changes."
            ),
        )
        def request_attendance_correction(
            original_attendance_id: Annotated[int, Field(ge=1)],
            reason: Annotated[str, Field(min_length=3, max_length=2000)],
            requested_check_in: datetime | None = None,
            requested_check_out: datetime | None = None,
            requested_work_mode: Literal["office", "wfh"] | None = None,
        ) -> str:
            """Submit a correction request for the signed-in employee."""
            if not has_permission(self.db, self.current_user, "attendance:create"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to request attendance corrections.",
                )

            correction_data = CorrectionCreate(
                original_attendance_id=original_attendance_id,
                requested_check_in=requested_check_in,
                requested_check_out=requested_check_out,
                requested_work_mode=requested_work_mode,
                reason=reason,
            )
            correction = attendance_service.create_correction(
                self.db,
                self.current_user,
                original_attendance_id=correction_data.original_attendance_id,
                requested_check_in=correction_data.requested_check_in,
                requested_check_out=correction_data.requested_check_out,
                requested_work_mode=correction_data.requested_work_mode,
                reason=correction_data.reason,
            )
            return json.dumps(
                _correction_summary(correction),
                default=str,
            )

        @tool(
            "get_attendance_corrections",
            description=(
                "List attendance correction requests visible to the signed-in "
                "employee, optionally filtered by request status."
            ),
        )
        def get_attendance_corrections(
            status_filter: Literal["Pending", "Approved", "Rejected"] | None = None,
        ) -> str:
            """Return visible attendance correction requests."""
            if not has_permission(self.db, self.current_user, "attendance:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view attendance corrections.",
                )
            corrections = attendance_service.list_corrections(
                self.db,
                self.current_user,
                status_filter=status_filter,
            )
            return json.dumps(
                [_correction_summary(correction) for correction in corrections],
                default=str,
            )

        @tool(
            "create_wfh_request",
            description=(
                "Request work from home for the signed-in employee on a future "
                "or current date. Use only when explicitly asked; provide the "
                "date and reason. A manager must review the request."
            ),
        )
        def create_wfh_request(
            request_date: date,
            reason: Annotated[str, Field(min_length=3, max_length=2000)],
        ) -> str:
            """Submit a WFH request for the authenticated employee."""
            if not has_permission(self.db, self.current_user, "attendance:create"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to request work from home.",
                )

            request = attendance_service.create_wfh_request(
                self.db,
                self.current_user,
                request_date=request_date,
                reason=reason,
            )
            return json.dumps(_wfh_request_summary(request), default=str)

        @tool(
            "get_wfh_requests",
            description=(
                "List WFH requests visible to the signed-in user, optionally "
                "filtered by Pending, Approved, or Rejected status."
            ),
        )
        def get_wfh_requests(
            status_filter: Literal["Pending", "Approved", "Rejected"] | None = None,
            limit: Annotated[int, Field(ge=1, le=100)] = 50,
        ) -> str:
            """Return WFH requests in the caller's access scope."""
            if not has_permission(self.db, self.current_user, "attendance:read"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to view WFH requests.",
                )

            requests = attendance_service.list_wfh_requests(
                self.db,
                self.current_user,
                status_filter=status_filter,
            )
            return json.dumps(
                [_wfh_request_summary(request) for request in requests[:limit]],
                default=str,
            )

        @tool(
            "review_wfh_request",
            description=(
                "Approve or reject an accessible employee's pending WFH "
                "request. Use only when the user explicitly asks for a review."
            ),
        )
        def review_wfh_request(
            request_id: Annotated[int, Field(ge=1)],
            decision: Literal["approved", "rejected"],
            comment: Annotated[str | None, Field(max_length=2000)] = None,
        ) -> str:
            """Review a WFH request using the attendance service's scope checks."""
            if not has_permission(self.db, self.current_user, "attendance:wfh"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to review WFH requests.",
                )

            request = attendance_service.review_wfh_request(
                self.db,
                self.current_user,
                request_id,
                approved=decision == "approved",
                comment=comment,
            )
            return json.dumps(_wfh_request_summary(request), default=str)

        @tool(
            "review_attendance_correction",
            description=(
                "Approve or reject an accessible employee's pending attendance "
                "correction. Use only when the user explicitly asks for a review."
            ),
        )
        def review_attendance_correction(
            correction_id: Annotated[int, Field(ge=1)],
            decision: Literal["approved", "rejected"],
            comment: Annotated[str | None, Field(max_length=2000)] = None,
        ) -> str:
            """Review an attendance correction using service-level scope checks."""
            if not has_permission(self.db, self.current_user, "attendance:correct"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You don't have permission to review attendance corrections.",
                )

            correction = attendance_service.review_correction(
                self.db,
                self.current_user,
                correction_id,
                approved=decision == "approved",
                comment=comment,
            )
            return json.dumps(_correction_summary(correction), default=str)

        return [
            check_in,
            check_out,
            get_today_attendance,
            get_attendance_history,
            get_attendance_summary,
            request_attendance_correction,
            get_attendance_corrections,
            create_wfh_request,
            get_wfh_requests,
            review_wfh_request,
            review_attendance_correction,
        ]


def _correction_summary(correction: AttendanceCorrection) -> dict[str, Any]:
    return {
        column.key: getattr(correction, column.key)
        for column in AttendanceCorrection.__table__.columns
    }
