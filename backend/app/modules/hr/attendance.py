import asyncio
import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import (
    Attendance,
    AttendanceException,
    AttendanceImportBatch,
    AttendancePunch,
    Employee,
    EmployeeRoster,
    Holiday,
    LeaveRequest,
    PayrollRun,
    Shift,
)
from app.modules.hr.outbox import enqueue_event
from app.modules.hr.schemas import (
    AttendanceCsvImportRequest,
    AttendanceReconcileRequest,
    EsslImportRequest,
    PunchCreate,
)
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


def _parse_punch_at(value: Any, fallback_date: date) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=timezone.utc)
    if value in (None, ""):
        return datetime.combine(fallback_date, time.min, tzinfo=timezone.utc)
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            if len(text) == 10:
                return datetime.combine(date.fromisoformat(text), time.min, tzinfo=timezone.utc)
            parsed = datetime.fromisoformat(text)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise ValueError(f"Invalid punch time: {value}") from exc
    raise ValueError(f"Invalid punch time: {value!r}")


def _normalize_csv_row(raw: dict[str, Any]) -> dict[str, Any]:
    normalized = {
        str(key).strip().lower().replace(" ", "_"): value
        for key, value in raw.items()
        if key is not None
    }
    employee_code = _field(
        normalized, "employee_code", "emp_code", "empcode", "employee_id", "code"
    )
    work_date = _field(normalized, "work_date", "date", "attendance_date", "punch_date")
    punch_at = _field(normalized, "punch_at", "punch_time", "datetime", "time")
    if punch_at and work_date and isinstance(punch_at, str) and "T" not in punch_at and " " not in punch_at:
        punch_at = f"{work_date} {punch_at}"
    punch_at = punch_at or work_date
    return {
        "EmpCode": employee_code,
        "PunchTime": punch_at,
        "PunchType": _field(normalized, "punch_type", "direction", "type") or "in",
        "PunchID": _field(normalized, "punch_id", "external_id", "id", "log_id"),
        "DeviceID": _field(normalized, "device_id", "machine_id", "device"),
        "work_date": work_date,
    }


def batch_payload(batch: AttendanceImportBatch) -> dict[str, Any]:
    return {
        "id": str(batch.id),
        "source": batch.source,
        "status": batch.status,
        "start_date": batch.start_date.isoformat() if batch.start_date else None,
        "end_date": batch.end_date.isoformat() if batch.end_date else None,
        "rows_received": batch.rows_received,
        "punches_created": batch.punches_created,
        "punches_existing": batch.punches_existing,
        "rows_failed": batch.rows_failed,
        "summaries_reconciled": batch.summaries_reconciled,
        "attempts": batch.attempts,
        "max_attempts": batch.max_attempts,
        "errors": batch.errors_json or {},
        "last_error": batch.last_error,
        "started_at": batch.started_at.isoformat() if batch.started_at else None,
        "completed_at": batch.completed_at.isoformat() if batch.completed_at else None,
        "next_attempt_at": batch.next_attempt_at.isoformat() if batch.next_attempt_at else None,
    }


def _import_result(batch: AttendanceImportBatch) -> dict[str, Any]:
    return {
        "batch_id": str(batch.id),
        "status": batch.status,
        "rows_received": batch.rows_received,
        "punches_created": batch.punches_created,
        "punches_existing": batch.punches_existing,
        "rows_failed": batch.rows_failed,
        "summaries_reconciled": batch.summaries_reconciled,
        "attempts": batch.attempts,
    }


async def _batch_actor(db: AsyncSession, batch: AttendanceImportBatch) -> User:
    if batch.created_by_id is None:
        raise ValidationError("Import batch actor is missing")
    user = await db.get(User, batch.created_by_id)
    if user is None:
        raise ValidationError("Import batch actor not found")
    return user


def _parse_csv_rows(text: str | None) -> list[dict[str, Any]]:
    if not text or not text.strip():
        raise ValidationError("CSV content is empty")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValidationError("CSV header row is required")
    rows: list[dict[str, Any]] = []
    for raw in reader:
        rows.append(_normalize_csv_row(raw))
    return rows


async def _fetch_essl_rows(
    base_url: str,
    app_key: str,
    start_date: date,
    end_date: date,
    timeout_seconds: float,
) -> list[dict[str, Any]]:
    url = base_url.rstrip("/") + "/api/WebAPI/GetAttendanceBetweenDates"
    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        response = await client.get(
            url,
            params={
                "AppKey": app_key,
                "StartDate": start_date.isoformat(),
                "EndDate": end_date.isoformat(),
            },
        )
        response.raise_for_status()
        data = response.json()
    if isinstance(data, dict) and data.get("Error"):
        raise ValidationError(f"ESSL device error: {data.get('Error')}")
    return _extract_punches(data)


async def _apply_rows(
    db: AsyncSession,
    user: User,
    batch: AttendanceImportBatch,
    rows: list[dict[str, Any]],
    *,
    start_date: date,
    reconcile: bool,
) -> None:
    batch.rows_received = len(rows)
    batch.punches_created = 0
    batch.punches_existing = 0
    batch.rows_failed = 0
    batch.summaries_reconciled = 0
    errors: list[dict[str, Any]] = []
    touched: set[tuple[UUID, date]] = set()
    for index, row in enumerate(rows, start=1):
        employee_code = _field(row, "EmpCode", "employee_code", "EmployeeCode", "emp_code")
        if employee_code in (None, ""):
            batch.rows_failed += 1
            errors.append({"row": index, "error": "employee_code is required"})
            continue
        employee = await db.scalar(
            select(Employee).where(
                Employee.tenant_id == user.tenant_id,
                Employee.employee_code == str(employee_code),
            )
        )
        if employee is None:
            batch.rows_failed += 1
            errors.append(
                {"row": index, "employee_code": str(employee_code), "error": "employee_not_found"}
            )
            continue
        raw_time = _field(row, "PunchTime", "punch_at", "LogTime", "DateTime")
        try:
            punch_at = _parse_punch_at(raw_time, start_date)
            punch_type = str(
                _field(row, "PunchType", "punch_type", "Direction") or "in"
            ).lower()
            external_id = str(
                _field(row, "PunchID", "external_id", "Id", "LogID")
                or f"{employee_code}:{punch_at.isoformat()}"
            )
            punch_payload = PunchCreate(
                employee_id=employee.id,
                punch_at=punch_at,
                punch_type=punch_type,
                device_id=str(_field(row, "DeviceID", "device_id", "MachineID") or "") or None,
                external_id=external_id,
                source=batch.source if batch.source != "essl" else "essl",
                work_date=punch_at.date(),
                raw_payload=row,
            )
            _, was_created = await create_punch(db, user, punch_payload)
        except Exception as exc:
            batch.rows_failed += 1
            errors.append(
                {
                    "row": index,
                    "employee_code": str(employee_code),
                    "error": str(exc)[:300],
                }
            )
            continue
        if was_created:
            batch.punches_created += 1
        else:
            batch.punches_existing += 1
        touched.add((employee.id, punch_at.date()))
    if reconcile:
        for employee_id, work_date in sorted(touched, key=lambda item: (str(item[0]), item[1])):
            summaries = await reconcile_attendance(
                db,
                user,
                AttendanceReconcileRequest(
                    employee_id=employee_id,
                    start_date=work_date,
                    end_date=work_date,
                    shift_code=None,
                    source=batch.source if batch.source != "essl" else "essl",
                ),
            )
            batch.summaries_reconciled += len(summaries)
    batch.errors_json = {"items": errors[:100]} if errors else {}
    await enqueue_event(
        db,
        user,
        "attendance.imported",
        "AttendanceImport",
        batch.id,
        {
            "batch_id": str(batch.id),
            "source": batch.source,
            "start_date": batch.start_date.isoformat() if batch.start_date else None,
            "end_date": batch.end_date.isoformat() if batch.end_date else None,
            "rows_received": batch.rows_received,
            "punches_created": batch.punches_created,
            "punches_existing": batch.punches_existing,
            "rows_failed": batch.rows_failed,
            "summaries_reconciled": batch.summaries_reconciled,
        },
        idempotency_key=f"attendance.import:{batch.id}",
    )


async def _fail_batch(
    db: AsyncSession, batch: AttendanceImportBatch, exc: Exception
) -> AttendanceImportBatch:
    now = datetime.now(timezone.utc)
    batch.last_error = str(exc)[:1000]
    batch.completed_at = None
    if batch.attempts < batch.max_attempts:
        batch.status = "queued"
        batch.next_attempt_at = now + timedelta(seconds=min(300, 2 ** batch.attempts))
    else:
        batch.status = "failed"
        batch.next_attempt_at = None
    batch.errors_json = {"last_error": batch.last_error}
    await db.flush()
    return batch


async def _execute_batch_once(
    db: AsyncSession,
    batch: AttendanceImportBatch,
    *,
    reconcile: bool = True,
    timeout_seconds: float = 15.0,
    app_key_override: str | None = None,
) -> AttendanceImportBatch:
    batch.attempts = (batch.attempts or 0) + 1
    batch.status = "processing"
    batch.started_at = datetime.now(timezone.utc)
    batch.next_attempt_at = None
    await db.flush()
    try:
        user = await _batch_actor(db, batch)
        if batch.source in ("essl", "device"):
            effective = await settings_service.resolve_all(db, tenant_id=user.tenant_id)
            base_url = batch.device_base_url or effective.get("hr.essl.device_base_url") or ""
            app_key = app_key_override or effective.get("hr.essl.app_key") or ""
            if not base_url:
                raise ValidationError("ESSL device base URL is not configured")
            if not app_key:
                raise ValidationError("ESSL AppKey is not configured")
            if batch.start_date is None or batch.end_date is None:
                raise ValidationError("ESSL import date range is required")
            rows = await _fetch_essl_rows(
                base_url,
                app_key,
                batch.start_date,
                batch.end_date,
                timeout_seconds,
            )
        else:
            rows = _parse_csv_rows(batch.csv_text)
        await _apply_rows(
            db,
            user,
            batch,
            rows,
            start_date=batch.start_date or date.today(),
            reconcile=reconcile,
        )
        batch.status = "completed"
        batch.completed_at = datetime.now(timezone.utc)
        batch.next_attempt_at = None
        batch.last_error = None
        await db.flush()
        return batch
    except Exception as exc:
        return await _fail_batch(db, batch, exc)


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
    batch = AttendanceImportBatch(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        source="essl",
        status="queued",
        start_date=payload.start_date,
        end_date=payload.end_date,
        device_base_url=base_url,
        max_attempts=max(1, payload.retries + 1),
        next_attempt_at=datetime.now(timezone.utc),
    )
    db.add(batch)
    await db.flush()
    if payload.async_processing:
        return _import_result(batch)
    for attempt in range(batch.max_attempts):
        await _execute_batch_once(
            db,
            batch,
            reconcile=payload.reconcile,
            timeout_seconds=payload.timeout_seconds,
            app_key_override=payload.app_key,
        )
        if batch.status == "completed":
            return _import_result(batch)
        if attempt < batch.max_attempts - 1 and payload.retry_backoff_seconds:
            await asyncio.sleep(payload.retry_backoff_seconds)
    raise ValidationError(f"ESSL import failed: {batch.last_error or 'unknown error'}")


async def import_csv(
    db: AsyncSession, user: User, payload: AttendanceCsvImportRequest
) -> dict[str, Any]:
    batch = AttendanceImportBatch(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        source=payload.source,
        status="queued",
        csv_text=payload.csv_text,
        max_attempts=1,
        next_attempt_at=datetime.now(timezone.utc),
    )
    db.add(batch)
    await db.flush()
    if payload.async_processing:
        return _import_result(batch)
    await _execute_batch_once(db, batch, reconcile=payload.reconcile)
    if batch.status != "completed":
        raise ValidationError(batch.last_error or "CSV import failed")
    return _import_result(batch)


async def retry_import_batch(
    db: AsyncSession, user: User, batch_id: UUID
) -> AttendanceImportBatch:
    batch = await db.scalar(
        select(AttendanceImportBatch).where(
            AttendanceImportBatch.id == batch_id,
            AttendanceImportBatch.tenant_id == user.tenant_id,
        )
    )
    if batch is None:
        raise ValidationError("Attendance import batch not found")
    if batch.status in ("queued", "processing"):
        return batch
    batch.status = "queued"
    batch.attempts = 0
    batch.rows_received = 0
    batch.punches_created = 0
    batch.punches_existing = 0
    batch.rows_failed = 0
    batch.summaries_reconciled = 0
    batch.errors_json = {}
    batch.last_error = None
    batch.started_at = None
    batch.completed_at = None
    batch.next_attempt_at = datetime.now(timezone.utc)
    await db.flush()
    await _execute_batch_once(db, batch)
    return batch


async def process_due_import_batches(
    db: AsyncSession, *, limit: int = 20, tenant_id: UUID | None = None
) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    stmt = (
        select(AttendanceImportBatch)
        .where(
            AttendanceImportBatch.status == "queued",
            AttendanceImportBatch.next_attempt_at.is_(None)
            | (AttendanceImportBatch.next_attempt_at <= now),
        )
        .order_by(AttendanceImportBatch.created_at)
        .limit(limit)
    )
    if tenant_id is not None:
        stmt = stmt.where(AttendanceImportBatch.tenant_id == tenant_id)
    batches = list((await db.scalars(stmt)).all())
    result = {"processed": 0, "completed": 0, "failed": 0, "queued": 0}
    for batch in batches:
        if batch.attempts >= batch.max_attempts:
            batch.status = "failed"
            batch.last_error = batch.last_error or "Maximum attempts exceeded"
            batch.next_attempt_at = None
            result["failed"] += 1
            continue
        await _execute_batch_once(db, batch)
        result["processed"] += 1
        if batch.status == "completed":
            result["completed"] += 1
        elif batch.status == "failed":
            result["failed"] += 1
        else:
            result["queued"] += 1
    await db.flush()
    return result


async def get_import_batch(
    db: AsyncSession, user: User, batch_id: UUID
) -> AttendanceImportBatch:
    batch = await db.scalar(
        select(AttendanceImportBatch).where(
            AttendanceImportBatch.id == batch_id,
            AttendanceImportBatch.tenant_id == user.tenant_id,
        )
    )
    if batch is None:
        raise ValidationError("Attendance import batch not found")
    return batch


async def list_import_batches(
    db: AsyncSession,
    user: User,
    *,
    page: int,
    size: int,
    status: str | None = None,
) -> tuple[list[AttendanceImportBatch], int]:
    from sqlalchemy import func

    conditions = [AttendanceImportBatch.tenant_id == user.tenant_id]
    if status:
        conditions.append(AttendanceImportBatch.status == status)
    total = int(
        (
            await db.scalar(
                select(func.count()).select_from(AttendanceImportBatch).where(*conditions)
            )
        )
        or 0
    )
    rows = list(
        (
            await db.scalars(
                select(AttendanceImportBatch)
                .where(*conditions)
                .order_by(AttendanceImportBatch.created_at.desc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).all()
    )
    return rows, total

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
