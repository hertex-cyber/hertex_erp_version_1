from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ValidationError
from app.modules.hr.models import AiSignal, Application, Attendance, Candidate, Employee, LeaveRequest, PayrollRun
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
        short_notice_leave = 0
        weekend_bridge_leave = 0
        for row in leave_rows:
            created_on = row.created_at.date() if getattr(row, "created_at", None) else row.start_date
            if (row.start_date - created_on).days <= 1:
                short_notice_leave += 1
            if row.start_date.weekday() in (0, 4):
                weekend_bridge_leave += 1
        leave_anomaly_score = Decimal(short_notice_leave * 2 + weekend_bridge_leave) / Decimal("10")
        features = {
            "late_days": late_days,
            "absent_days": absent_days,
            "overtime_minutes": overtime,
            "leave_days": str(leave_days),
            "short_notice_leave_requests": short_notice_leave,
            "monday_friday_leave_requests": weekend_bridge_leave,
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
        if leave_rows and leave_anomaly_score > 0:
            candidates.append(
                (
                    "leave_pattern_anomaly",
                    leave_anomaly_score,
                    "Leave requests show frequent short-notice or Monday/Friday patterns; verify policy and wellbeing context.",
                    {"proposed_action": "manager_review", "tier": "A2"},
                )
            )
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

    async def add_tenant_signal(
        subject_type: str,
        subject_id,
        code: str,
        score: Decimal,
        features: dict,
        explanation: str,
        proposed: dict,
    ) -> None:
        if signal_type and signal_type != code:
            return
        score = min(Decimal("1"), max(Decimal("0"), score))
        existing = await db.scalar(
            select(AiSignal).where(
                AiSignal.tenant_id == user.tenant_id,
                AiSignal.subject_type == subject_type,
                AiSignal.subject_id == subject_id,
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
            return
        signal = AiSignal(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            subject_type=subject_type,
            subject_id=subject_id,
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

    runs = list(
        (
            await db.scalars(
                select(PayrollRun)
                .where(PayrollRun.tenant_id == user.tenant_id)
                .order_by(PayrollRun.period.desc())
                .limit(2)
            )
        ).all()
    )
    if len(runs) == 2:
        current_run, previous_run = runs
        previous_net = Decimal(str(previous_run.total_net or 0))
        current_net = Decimal(str(current_run.total_net or 0))
        if previous_net > 0:
            variance = abs(current_net - previous_net) / previous_net
            await add_tenant_signal(
                "PayrollRun",
                current_run.id,
                "payroll_variance",
                variance * Decimal("5"),
                {
                    "current_period": current_run.period,
                    "previous_period": previous_run.period,
                    "current_net": str(current_net),
                    "previous_net": str(previous_net),
                    "variance_ratio": str(variance.quantize(Decimal("0.0001"))),
                },
                "Payroll net total changed materially versus the previous run; review headcount, salary and adjustments.",
                {"proposed_action": "payroll_review", "tier": "A2"},
            )

    candidates_rows = list(
        (
            await db.scalars(
                select(Candidate).where(Candidate.tenant_id == user.tenant_id)
            )
        ).all()
    )
    application_rows = list(
        (
            await db.scalars(
                select(Application).where(Application.tenant_id == user.tenant_id)
            )
        ).all()
    )
    apps_by_candidate: dict = {}
    phones: dict[str, list] = {}
    names: dict[str, list] = {}
    for app in application_rows:
        apps_by_candidate.setdefault(app.candidate_id, []).append(app)
    for candidate in candidates_rows:
        if candidate.phone:
            phones.setdefault(candidate.phone.strip(), []).append(candidate)
        full_name = f"{candidate.first_name} {candidate.last_name}".strip().lower()
        names.setdefault(full_name, []).append(candidate)
    for candidate in candidates_rows:
        apps = apps_by_candidate.get(candidate.id, [])
        ratings = [Decimal(str(app.rating)) for app in apps if app.rating is not None]
        average_rating = sum(ratings, Decimal("0")) / len(ratings) if ratings else Decimal("0")
        skills = candidate.skills_json or {}
        skill_count = 0
        if isinstance(skills, dict):
            for value in skills.values():
                if isinstance(value, list):
                    skill_count += len(value)
                elif value:
                    skill_count += 1
        elif isinstance(skills, list):
            skill_count = len(skills)
        fit_score = (
            min(Decimal("1"), Decimal(skill_count) / Decimal("10")) * Decimal("0.4")
            + min(Decimal("1"), average_rating / Decimal("5")) * Decimal("0.6")
        )
        if apps or skill_count:
            await add_tenant_signal(
                "Candidate",
                candidate.id,
                "candidate_fit",
                fit_score,
                {
                    "skill_count": skill_count,
                    "application_count": len(apps),
                    "average_rating": str(average_rating.quantize(Decimal("0.01"))),
                    "talent_pool": candidate.talent_pool,
                },
                "Candidate fit indicator from recorded skills and interview ratings; supports recruiter prioritisation only.",
                {"proposed_action": "recruiter_screen", "tier": "A2"},
            )
        full_name = f"{candidate.first_name} {candidate.last_name}".strip().lower()
        duplicate_count = 0
        if candidate.phone:
            duplicate_count += max(0, len(phones.get(candidate.phone.strip(), [])) - 1)
        duplicate_count += max(0, len(names.get(full_name, [])) - 1)
        if duplicate_count:
            await add_tenant_signal(
                "Candidate",
                candidate.id,
                "duplicate_candidate",
                Decimal(duplicate_count) / Decimal("3"),
                {
                    "duplicate_count": duplicate_count,
                    "email": candidate.email,
                    "phone": candidate.phone,
                },
                "Candidate shares phone or name with another candidate record; verify identity before merging or contacting.",
                {"proposed_action": "dedupe_review", "tier": "A2"},
            )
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
