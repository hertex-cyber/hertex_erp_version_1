from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import (
    Attendance,
    AttendanceException,
    AttendancePunch,
    Employee,
    EmployeeRoster,
    Holiday,
    LeaveRequest,
    PayrollRun,
    Shift,
)
from app.modules.hr.outbox import enqueue_event
from app.modules.hr.schemas import AttendanceReconcileRequest, EsslImportRequest, PunchCreate
from app.modules.identity.models import User
from app.modules.settings.service import settings_service

EXPECTED_MINUTES = 480
LATE_GRACE_MINUTES = 15
FINALIZED_RUN_STATUSES = ("processed", "paid", "closed")


async def assert_period_open(db: AsyncSession, tenant_id: Any, work_date: date) -> None:
    period = work_date.strftime("%Y-%m")
    run = await db.scalar(
        select(PayrollRun).where(
            PayrollRun.tenant_id == tenant_id,
            PayrollRun.period == period,
            PayrollRun.status.in_(FINALIZED_RUN_STATUSES),
        )
    )
    if run is not None:
        raise ConflictError(f"{period} is finalized; create a payroll adjustment instead")


def _as_datetime(value: Any, fallback_date: date) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=timezone.utc)
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.combine(fallback_date, time.min, tzinfo=timezone.utc)


def _extract_punches(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("Attendance", "attendance", "data", "Data", "Punches", "punches"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
    return []


def _field(row: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return None


async def create_punch(
    db: AsyncSession, user: User, payload: PunchCreate
) -> tuple[AttendancePunch, bool]:
    existing = await db.scalar(
        select(AttendancePunch).where(
            AttendancePunch.tenant_id == user.tenant_id,
            AttendancePunch.source == payload.source,
            AttendancePunch.external_id == payload.external_id,
        )
    )
    if existing is not None:
        return existing, False
    punch = AttendancePunch(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        employee_id=payload.employee_id,
        punch_at=payload.punch_at,
        punch_type=payload.punch_type,
        device_id=payload.device_id,
        external_id=payload.external_id,
        source=payload.source,
        work_date=payload.work_date or payload.punch_at.date(),
        raw_payload=payload.raw_payload or {},
    )
    db.add(punch)
    await db.flush()
    return punch, True


async def reconcile_attendance(
    db: AsyncSession, user: User, payload: AttendanceReconcileRequest
) -> list[Attendance]:
    await assert_period_open(db, user.tenant_id, payload.start_date)
    await assert_period_open(db, user.tenant_id, payload.end_date)
    employee = await db.scalar(
        select(Employee).where(
            Employee.id == payload.employee_id,
            Employee.tenant_id == user.tenant_id,
        )
    )
    if employee is None:
        raise ValidationError("Employee not found")
    results: list[Attendance] = []
    current = payload.start_date
    while current <= payload.end_date:
        punches = list(
            (
                await db.scalars(
                    select(AttendancePunch)
                    .where(
                        AttendancePunch.tenant_id == user.tenant_id,
                        AttendancePunch.employee_id == payload.employee_id,
                        AttendancePunch.work_date == current,
                    )
                    .order_by(AttendancePunch.punch_at)
                )
            ).all()
        )
        leave = await db.scalar(
            select(LeaveRequest).where(
                LeaveRequest.tenant_id == user.tenant_id,
                LeaveRequest.employee_id == payload.employee_id,
                LeaveRequest.status.in_(("approved", "consumed")),
                LeaveRequest.start_date <= current,
                LeaveRequest.end_date >= current,
            )
        )
        flags: dict[str, Any] = {}
        roster = await db.scalar(
            select(EmployeeRoster).where(
                EmployeeRoster.tenant_id == user.tenant_id,
                EmployeeRoster.employee_id == payload.employee_id,
                EmployeeRoster.work_date == current,
            )
        )
        holiday = await db.scalar(
            select(Holiday).where(
                Holiday.tenant_id == user.tenant_id,
                Holiday.holiday_date == current,
                Holiday.active.is_(True),
                Holiday.location.in_(
                    ("ALL", employee.work_location or "__none__", (roster.location if roster else None) or "__none__")
                ),
            )
        )
        is_non_working_day = bool(
            holiday
            or (roster is not None and (roster.is_holiday or roster.is_week_off))
        )
        if not punches:
            if leave:
                status = "leave"
            elif is_non_working_day:
                status = "holiday"
            else:
                status = "absent"
            first = last = None
            worked = 0
        else:
            first = punches[0].punch_at
            last = punches[-1].punch_at
            worked = int((last - first).total_seconds() // 60)
            if len(punches) < 2:
                flags["missing_pair"] = True
            if len(punches) > 4:
                flags["duplicate_punch"] = True
            if first.time() > time(9, LATE_GRACE_MINUTES):
                flags["late"] = True
            if last.time() < time(17, 0):
                flags["early_exit"] = True
            status = "exception" if flags else "present"
            if worked < EXPECTED_MINUTES // 2:
                status = "half_day" if not flags else "exception"
            elif worked < EXPECTED_MINUTES - LATE_GRACE_MINUTES and not flags:
                status = "late"
        summary = await db.scalar(
            select(Attendance).where(
                Attendance.tenant_id == user.tenant_id,
                Attendance.employee_id == payload.employee_id,
                Attendance.work_date == current,
            )
        )
        if summary is None:
            summary = Attendance(
                tenant_id=user.tenant_id,
                created_by_id=user.id,
                employee_id=payload.employee_id,
                work_date=current,
            )
            db.add(summary)
        summary.check_in = first.time() if first else None
        summary.check_out = last.time() if last else None
        summary.first_punch_at = first
        summary.last_punch_at = last
        summary.worked_minutes = max(worked, 0)
        summary.overtime_minutes = max(worked - EXPECTED_MINUTES, 0)
        summary.late_minutes = LATE_GRACE_MINUTES if flags.get("late") else 0
        summary.early_exit_minutes = LATE_GRACE_MINUTES if flags.get("early_exit") else 0
        summary.status = status
        shift_code = payload.shift_code
        if shift_code is None and roster is not None and roster.shift_id is not None:
            shift_code = await db.scalar(
                select(Shift.code).where(
                    Shift.id == roster.shift_id,
                    Shift.tenant_id == user.tenant_id,
                )
            )
        summary.shift_code = shift_code
        summary.source = payload.source
        summary.exception_flags = flags or None
        summary.version = (summary.version or 0) + 1

        await db.flush()
        existing_exception = await db.scalar(
            select(AttendanceException).where(
                AttendanceException.tenant_id == user.tenant_id,
                AttendanceException.employee_id == payload.employee_id,
                AttendanceException.work_date == current,
                AttendanceException.resolution_status == "open",
            )
        )
        if flags and existing_exception is None:
            db.add(
                AttendanceException(
                    tenant_id=user.tenant_id,
                    created_by_id=user.id,
                    employee_id=payload.employee_id,
                    work_date=current,
                    attendance_id=summary.id,
                    exception_type=",".join(sorted(flags)),
                    source=payload.source,
                )
            )
        elif not flags and existing_exception is not None:
            existing_exception.resolution_status = "auto_resolved"
            existing_exception.resolved_at = datetime.now(timezone.utc)
        results.append(summary)
        current = date.fromordinal(current.toordinal() + 1)
    await db.flush()
    return results


async def import_essl(
    db: AsyncSession, user: User, payload: EsslImportRequest
) -> dict[str, Any]:
    if payload.end_date < payload.start_date:
        raise ValidationError("end_date must not precede start_date")
    effective = await settings_service.resolve_all(db, tenant_id=user.tenant_id)
    base_url = payload.device_base_url or effective.get("hr.essl.device_base_url") or ""
    app_key = payload.app_key or effective.get("hr.essl.app_key") or ""
    if not base_url:
        raise ValidationError("ESSL device base URL is not configured")
    if not app_key:
        raise ValidationError("ESSL AppKey is not configured")
    url = base_url.rstrip("/") + "/api/WebAPI/GetAttendanceBetweenDates"
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            url,
            params={
                "AppKey": app_key,
                "StartDate": payload.start_date.isoformat(),
                "EndDate": payload.end_date.isoformat(),
            },
        )
        response.raise_for_status()
        rows = _extract_punches(response.json())
    created = 0
    touched: set[tuple[Any, date]] = set()
    for row in rows:
        employee_code = _field(row, "EmpCode", "employee_code", "EmployeeCode", "emp_code")
        if employee_code is None:
            continue
        employee = await db.scalar(
            select(Employee).where(
                Employee.tenant_id == user.tenant_id,
                Employee.employee_code == str(employee_code),
            )
        )
        if employee is None:
            continue
        raw_time = _field(row, "PunchTime", "punch_at", "LogTime", "DateTime")
        punch_at = _as_datetime(raw_time, payload.start_date)
        external_id = str(
            _field(row, "PunchID", "external_id", "Id", "LogID")
            or f"{employee_code}:{punch_at.isoformat()}"
        )
        punch_payload = PunchCreate(
            employee_id=employee.id,
            punch_at=punch_at,
            punch_type=str(_field(row, "PunchType", "punch_type", "Direction") or "in").lower(),
            device_id=str(_field(row, "DeviceID", "device_id", "MachineID") or "") or None,
            external_id=external_id,
            source="essl",
            work_date=punch_at.date(),
            raw_payload=row,
        )
        _, was_created = await create_punch(db, user, punch_payload)
        if was_created:
            created += 1
        touched.add((employee.id, punch_at.date()))
    summaries: list[Attendance] = []
    for employee_id, work_date in sorted(touched, key=lambda item: (str(item[0]), item[1])):
        summaries.extend(
            await reconcile_attendance(
                db,
                user,
                AttendanceReconcileRequest(
                    employee_id=employee_id,
                    start_date=work_date,
                    end_date=work_date,
                    shift_code=None,
                    source="essl",
                ),
            )
        )
    await enqueue_event(
        db,
        user,
        "attendance.imported",
        "AttendanceImport",
        user.id,
        {
            "start_date": payload.start_date.isoformat(),
            "end_date": payload.end_date.isoformat(),
            "created": created,
            "summaries": len(summaries),
        },
        idempotency_key=f"essl:{user.tenant_id}:{payload.start_date}:{payload.end_date}",
    )
    return {
        "rows_received": len(rows),
        "punches_created": created,
        "summaries_reconciled": len(summaries),
    }


async def resolve_exception(
    db: AsyncSession, user: User, exception_id: Any, status: str | None, notes: str | None
) -> AttendanceException:
    exception = await db.scalar(
        select(AttendanceException).where(
            AttendanceException.id == exception_id,
            AttendanceException.tenant_id == user.tenant_id,
        )
    )
    if exception is None:
        raise ValidationError("Attendance exception not found")
    await assert_period_open(db, user.tenant_id, exception.work_date)
    exception.resolution_status = "resolved"
    exception.resolution_notes = notes
    exception.resolved_by_id = user.id
    exception.resolved_at = datetime.now(timezone.utc)
    if exception.attendance_id is not None:
        summary = await db.get(Attendance, exception.attendance_id)
        if summary is not None:
            summary.status = status or "present"
            summary.version = (summary.version or 0) + 1
    await db.flush()
    return exception


def attendance_payload(summary: Attendance) -> dict[str, Any]:
    return {
        "id": str(summary.id),
        "employee_id": str(summary.employee_id),
        "work_date": summary.work_date.isoformat(),
        "status": summary.status,
        "worked_minutes": summary.worked_minutes,
        "overtime_minutes": summary.overtime_minutes,
        "decimal_hours": str((Decimal(summary.worked_minutes) / 60).quantize(Decimal("0.001"))),
    }
