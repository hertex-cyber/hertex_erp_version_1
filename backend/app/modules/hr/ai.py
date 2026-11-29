from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import AiSignal, Attendance, Employee, LeaveRequest
from app.modules.hr.outbox import enqueue_event
from app.modules.identity.models import User

MODEL_VERSION = "hr-rules-1.0"
REVIEWABLE_TIERS = {"A3", "A4", "A5"}


async def generate_signals(
    db: AsyncSession, user: User, *, period: str | None = None, signal_type: str | None = None
) -> list[AiSignal]:
    employees = list(
        (
            await db.scalars(
                select(Employee).where(
                    Employee.tenant_id == user.tenant_id,
                    Employee.is_active.is_(True),
                )
            )
        ).all()
    )
    created: list[AiSignal] = []
    for employee in employees:
        attendance = list(
            (
                await db.scalars(
                    select(Attendance).where(
                        Attendance.tenant_id == user.tenant_id,
                        Attendance.employee_id == employee.id,
                    )
                )
            ).all()
        )
        late_days = sum(1 for row in attendance if row.late_minutes > 0)
        absent_days = sum(1 for row in attendance if row.status in ("absent", "exception"))
        overtime = sum(row.overtime_minutes for row in attendance)
        leave_rows = list(
            (
                await db.scalars(
                    select(LeaveRequest).where(
                        LeaveRequest.tenant_id == user.tenant_id,
                        LeaveRequest.employee_id == employee.id,
                        LeaveRequest.status.in_(("approved", "consumed")),
                    )
                )
            ).all()
        )
        leave_days = sum((row.days for row in leave_rows), Decimal("0"))
        features = {
            "late_days": late_days,
            "absent_days": absent_days,
            "overtime_minutes": overtime,
            "leave_days": str(leave_days),
        }
        candidates = [
            (
                "attrition_risk",
                Decimal(late_days * 2 + absent_days * 3 + leave_days / 2) / 10,
                "Attendance and leave pattern indicator; not a performance judgement.",
                {"proposed_action": "manager_check_in", "tier": "A3"},
            ),
            (
                "overtime_concern",
                Decimal(overtime) / 480,
                "Overtime is above the normal weekly threshold.",
                {"proposed_action": "workload_review", "tier": "A2"},
            ),
        ]
        for code, score, explanation, proposed in candidates:
            if signal_type and signal_type != code:
                continue
            score = min(Decimal("1"), max(Decimal("0"), score))
            existing = await db.scalar(
                select(AiSignal).where(
                    AiSignal.tenant_id == user.tenant_id,
                    AiSignal.subject_type == "Employee",
                    AiSignal.subject_id == employee.id,
                    AiSignal.signal_type == code,
                    AiSignal.review_status == "pending",
                )
            )
            if existing is not None:
                existing.score = score
                existing.features_json = features
                existing.explanation = explanation
                existing.model_version = MODEL_VERSION
                existing.generated_at = datetime.now(timezone.utc)
                created.append(existing)
                continue
            signal = AiSignal(
                tenant_id=user.tenant_id,
                created_by_id=user.id,
                subject_type="Employee",
                subject_id=employee.id,
                signal_type=code,
                score=score,
                features_json=features,
                explanation=explanation,
                model_version=MODEL_VERSION,
                generated_at=datetime.now(timezone.utc),
                review_status="pending",
                proposed_json=proposed,
            )
            db.add(signal)
            created.append(signal)
    await db.flush()
    if created:
        await enqueue_event(
            db,
            user,
            "ai.signals.generated",
            "AiSignal",
            user.id,
            {"count": len(created), "period": period},
            idempotency_key=f"ai.signals:{user.tenant_id}:{period}:{len(created)}",
        )
    return created


async def review_signal(
    db: AsyncSession, user: User, signal: AiSignal, *, review_status: str, notes: str | None
) -> AiSignal:
    if review_status not in ("accepted", "rejected", "dismissed", "escalated"):
        raise ValidationError("Unsupported AI signal review status")
    if signal.review_status not in ("pending", "accepted", "escalated"):
        raise ConflictError("AI signal is already finalized")
    tier = (signal.proposed_json or {}).get("tier")
    if tier in REVIEWABLE_TIERS and review_status not in ("accepted", "rejected", "escalated"):
        raise ValidationError("High-tier AI signals require accept, reject, or escalate")
    signal.review_status = review_status
    signal.reviewed_by_id = user.id
    signal.on_behalf_of_id = user.id
    signal.explanation = f"{signal.explanation or ''} Review: {notes}" if notes else signal.explanation
    await db.flush()
    await enqueue_event(
        db,
        user,
        "ai.signal.reviewed",
        "AiSignal",
        signal.id,
        {"signal_id": str(signal.id), "review_status": review_status},
        idempotency_key=f"ai.signal.review:{signal.id}:{review_status}",
    )
    return signal
