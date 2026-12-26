from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.deps import require_permissions
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.session import get_db
from app.modules.hr.models import (
    BenefitEnrollment,
    BenefitPlan,
    CaseAction,
    CompensationBenchmark,
    Course,
    CourseAssignment,
    Employee,
    EmployeeCase,
    EmployeeLoan,
    FeedbackEntry,
    Goal,
    HeadcountPlan,
    PerformanceReview,
    Position,
    ReimbursementClaim,
    ReviewCycle,
    SuccessionCandidate,
    SuccessionPlan,
)
from app.modules.hr.schemas import (
    BenefitEnrollmentCreateRequest,
    BenefitEnrollmentDecisionRequest,
    CaseActionCreateRequest,
    CaseAssignRequest,
    CaseCloseRequest,
    CourseAssignmentCreateRequest,
    CourseProgressRequest,
    EmployeeCaseCreateRequest,
    EmployeeLoanCreateRequest,
    EmployeeLoanDecisionRequest,
    EmployeeLoanRepaymentRequest,
    FeedbackCreateRequest,
    FeedbackSubmitRequest,
    GoalCreateRequest,
    GoalProgressRequest,
    GoalUpdateRequest,
    HeadcountPlanCreateRequest,
    HeadcountPlanDecisionRequest,
    HeadcountPlanUpdateRequest,
    PerformanceManagerReviewRequest,
    PerformanceReviewCreateRequest,
    PerformanceSelfReviewRequest,
    ReimbursementClaimCreateRequest,
    ReimbursementDecisionRequest,
    ReimbursementPayRequest,
    ReviewCycleDecisionRequest,
    ReviewCycleLaunchRequest,
    SuccessionCandidateCreateRequest,
    SuccessionCandidateUpdateRequest,
    SuccessionPlanCreateRequest,
    SuccessionPlanDecisionRequest,
)
from app.modules.identity.models import User

router = APIRouter()

MONEY = Decimal("0.01")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _scoped(stmt, user: User, column):
    if not user.is_superuser and user.tenant_id is not None:
        return stmt.where(column == user.tenant_id)
    return stmt


async def _get(db: AsyncSession, model, item_id: Any, user: User):
    obj = await db.get(model, item_id)
    if obj is None or (not user.is_superuser and user.tenant_id and obj.tenant_id != user.tenant_id):
        raise NotFoundError(f"{model.__name__} not found")
    return obj


async def _audit(
    db: AsyncSession,
    user: User,
    request: Request,
    action: str,
    entity: str,
    entity_id: Any,
    changes: dict[str, Any] | None = None,
) -> None:
    await record_audit(
        db,
        user=user,
        action=action,
        module="hr",
        entity=entity,
        entity_id=entity_id,
        changes=jsonable_encoder(changes or {}),
        request=request,
    )


async def _employee(db: AsyncSession, user: User, employee_id: UUID) -> Employee:
    employee = await db.get(Employee, employee_id)
    if employee is None or (not user.is_superuser and user.tenant_id and employee.tenant_id != user.tenant_id):
        raise ValidationError("Employee not found in this tenant")
    return employee


async def _current_employee(db: AsyncSession, user: User) -> Employee:
    stmt = select(Employee).where(Employee.user_id == user.id)
    stmt = _scoped(stmt, user, Employee.tenant_id)
    employee = await db.scalar(stmt)
    if employee is None:
        raise NotFoundError("No employee profile is linked to this user")
    return employee


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def _page(items: list[Any], total: int, page: int, size: int) -> dict[str, Any]:
    pages = max(1, (total + size - 1) // size)
    return {"items": items, "total": total, "page": page, "size": size, "pages": pages}


@router.post("/review-cycles/{cycle_id}/decision", tags=["HR · Performance"])
async def review_cycle_decision(
    cycle_id: UUID,
    payload: ReviewCycleDecisionRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.reviewcycle.update")),
    db: AsyncSession = Depends(get_db),
):
    cycle = await _get(db, ReviewCycle, cycle_id, user)
    transitions = {
        ("draft", "activate"): "active",
        ("active", "calibrate"): "calibration",
        ("active", "close"): "closed",
        ("calibration", "close"): "closed",
    }
    next_status = transitions.get((cycle.status, payload.action))
    if next_status is None:
        raise ConflictError(f"Illegal ReviewCycle transition: {cycle.status} --{payload.action}-->")
    cycle.status = next_status
    if payload.notes:
        cycle.description = payload.notes
    cycle.version += 1
    await _audit(db, user, request, payload.action, "ReviewCycle", cycle.id, {"status": next_status})
    await db.commit()
    await db.refresh(cycle)
    return cycle


@router.post("/review-cycles/{cycle_id}/launch", tags=["HR · Performance"])
async def launch_review_cycle(
    cycle_id: UUID,
    payload: ReviewCycleLaunchRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.reviewcycle.update")),
    db: AsyncSession = Depends(get_db),
):
    cycle = await _get(db, ReviewCycle, cycle_id, user)
    if cycle.status != "active":
        raise ConflictError("Activate the review cycle before launching reviews")
    if payload.employee_ids:
        employees = [await _employee(db, user, employee_id) for employee_id in set(payload.employee_ids)]
    else:
        stmt = _scoped(
            select(Employee).where(Employee.status.in_(("active", "on_leave", "notice_period"))),
            user,
            Employee.tenant_id,
        )
        employees = list((await db.scalars(stmt)).all())
    if payload.reviewer_id is not None:
        await _employee(db, user, payload.reviewer_id)
    existing_stmt = _scoped(
        select(PerformanceReview.employee_id).where(PerformanceReview.review_cycle_id == cycle.id),
        user,
        PerformanceReview.tenant_id,
    )
    existing = set((await db.scalars(existing_stmt)).all())
    created: list[PerformanceReview] = []
    for employee in employees:
        if employee.id in existing:
            continue
        review = PerformanceReview(
            tenant_id=cycle.tenant_id,
            created_by_id=user.id,
            review_cycle_id=cycle.id,
            employee_id=employee.id,
            reviewer_id=payload.reviewer_id or employee.reporting_manager_id,
            status="draft",
        )
        db.add(review)
        created.append(review)
    await db.flush()
    await _audit(
        db,
        user,
        request,
        "launch",
        "ReviewCycle",
        cycle.id,
        {"created": len(created), "existing": len(existing)},
    )
    await db.commit()
    return {
        "cycle_id": str(cycle.id),
        "created": len(created),
        "existing": len(existing),
        "items": [str(review.id) for review in created],
    }


@router.post("/performance-reviews", tags=["HR · Performance"])
async def create_performance_review(
    payload: PerformanceReviewCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.performancereview.create")),
    db: AsyncSession = Depends(get_db),
):
    cycle = await _get(db, ReviewCycle, payload.review_cycle_id, user)
    employee = await _employee(db, user, payload.employee_id)
    if payload.reviewer_id is not None:
        await _employee(db, user, payload.reviewer_id)
    duplicate = await db.scalar(
        _scoped(
            select(PerformanceReview).where(
                PerformanceReview.review_cycle_id == cycle.id,
                PerformanceReview.employee_id == employee.id,
            ),
            user,
            PerformanceReview.tenant_id,
        )
    )
    if duplicate is not None:
        raise ConflictError("A performance review already exists for this employee and cycle")
    review = PerformanceReview(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        review_cycle_id=cycle.id,
        employee_id=employee.id,
        reviewer_id=payload.reviewer_id or employee.reporting_manager_id,
        status="draft",
    )
    db.add(review)
    await db.flush()
    await _audit(db, user, request, "create", "PerformanceReview", review.id, payload.model_dump())
    await db.commit()
    await db.refresh(review)
    return review


@router.post("/performance-reviews/{review_id}/self-review", tags=["HR · Performance"])
async def submit_self_review(
    review_id: UUID,
    payload: PerformanceSelfReviewRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.performancereview.update")),
    db: AsyncSession = Depends(get_db),
):
    review = await _get(db, PerformanceReview, review_id, user)
    if review.status != "draft":
        raise ConflictError("Only draft performance reviews accept a self review")
    review.self_comments = payload.self_comments
    review.ratings_json = payload.ratings_json
    if payload.overall_rating is not None:
        review.overall_rating = payload.overall_rating
    review.status = "self_submitted"
    review.self_submitted_at = _now()
    review.version += 1
    await _audit(db, user, request, "self_review", "PerformanceReview", review.id, payload.model_dump())
    await db.commit()
    await db.refresh(review)
    return review


@router.post("/performance-reviews/{review_id}/manager-review", tags=["HR · Performance"])
async def submit_manager_review(
    review_id: UUID,
    payload: PerformanceManagerReviewRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.performancereview.update")),
    db: AsyncSession = Depends(get_db),
):
    review = await _get(db, PerformanceReview, review_id, user)
    if review.status not in ("draft", "self_submitted"):
        raise ConflictError("Performance review cannot accept a manager review in its current state")
    if payload.reviewer_id is not None:
        await _employee(db, user, payload.reviewer_id)
        review.reviewer_id = payload.reviewer_id
    review.manager_comments = payload.manager_comments
    review.ratings_json = payload.ratings_json or review.ratings_json
    review.development_plan = payload.development_plan
    if payload.overall_rating is not None:
        review.overall_rating = payload.overall_rating
    review.status = "manager_submitted"
    review.manager_submitted_at = _now()
    review.version += 1
    await _audit(db, user, request, "manager_review", "PerformanceReview", review.id, payload.model_dump())
    await db.commit()
    await db.refresh(review)
    return review


@router.post("/performance-reviews/{review_id}/complete", tags=["HR · Performance"])
async def complete_performance_review(
    review_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("hr.performancereview.update")),
    db: AsyncSession = Depends(get_db),
):
    review = await _get(db, PerformanceReview, review_id, user)
    if review.status != "manager_submitted":
        raise ConflictError("Manager review must be submitted before completion")
    review.status = "completed"
    review.completed_at = _now()
    review.version += 1
    await _audit(db, user, request, "complete", "PerformanceReview", review.id, {"status": "completed"})
    await db.commit()
    await db.refresh(review)
    return review


@router.post("/goals", tags=["HR · Performance"])
async def create_goal(
    payload: GoalCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.goal.create")),
    db: AsyncSession = Depends(get_db),
):
    employee = await _employee(db, user, payload.employee_id)
    if payload.review_cycle_id is not None:
        await _get(db, ReviewCycle, payload.review_cycle_id, user)
    if payload.parent_goal_id is not None:
        parent = await _get(db, Goal, payload.parent_goal_id, user)
        if parent.employee_id != employee.id:
            raise ValidationError("Parent goal must belong to the same employee")
    goal = Goal(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        status="active",
        progress=0,
        **payload.model_dump(),
    )
    db.add(goal)
    await db.flush()
    await _audit(db, user, request, "create", "Goal", goal.id, payload.model_dump())
    await db.commit()
    await db.refresh(goal)
    return goal


@router.patch("/goals/{goal_id}", tags=["HR · Performance"])
async def update_goal(
    goal_id: UUID,
    payload: GoalUpdateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.goal.update")),
    db: AsyncSession = Depends(get_db),
):
    goal = await _get(db, Goal, goal_id, user)
    if goal.status == "cancelled":
        raise ConflictError("Cancelled goals cannot be edited")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(goal, field, value)
    goal.version += 1
    await _audit(db, user, request, "update", "Goal", goal.id, payload.model_dump(exclude_unset=True))
    await db.commit()
    await db.refresh(goal)
    return goal


@router.post("/goals/{goal_id}/progress", tags=["HR · Performance"])
async def update_goal_progress(
    goal_id: UUID,
    payload: GoalProgressRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.goal.update")),
    db: AsyncSession = Depends(get_db),
):
    goal = await _get(db, Goal, goal_id, user)
    if goal.status == "cancelled":
        raise ConflictError("Cancelled goals cannot be updated")
    goal.progress = payload.progress
    goal.status = "completed" if payload.progress >= 100 else "active"
    goal.version += 1
    await _audit(db, user, request, "progress", "Goal", goal.id, payload.model_dump())
    await db.commit()
    await db.refresh(goal)
    return goal


@router.post("/feedback", tags=["HR · Performance"])
async def create_feedback(
    payload: FeedbackCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.feedback.create")),
    db: AsyncSession = Depends(get_db),
):
    await _employee(db, user, payload.subject_employee_id)
    if payload.reviewer_employee_id is not None:
        await _employee(db, user, payload.reviewer_employee_id)
    if payload.review_cycle_id is not None:
        await _get(db, ReviewCycle, payload.review_cycle_id, user)
    entry = FeedbackEntry(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        status="requested",
        **payload.model_dump(),
    )
    db.add(entry)
    await db.flush()
    await _audit(db, user, request, "create", "FeedbackEntry", entry.id, payload.model_dump())
    await db.commit()
    await db.refresh(entry)
    return entry


@router.post("/feedback/{feedback_id}/submit", tags=["HR · Performance"])
async def submit_feedback(
    feedback_id: UUID,
    payload: FeedbackSubmitRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.feedback.update")),
    db: AsyncSession = Depends(get_db),
):
    entry = await _get(db, FeedbackEntry, feedback_id, user)
    if entry.status != "requested":
        raise ConflictError("Feedback has already been submitted")
    entry.rating = payload.rating
    entry.comments = payload.comments
    entry.status = "submitted"
    entry.submitted_at = _now()
    entry.version += 1
    await _audit(db, user, request, "submit", "FeedbackEntry", entry.id, payload.model_dump())
    await db.commit()
    await db.refresh(entry)
    return entry


@router.post("/feedback/{feedback_id}/acknowledge", tags=["HR · Performance"])
async def acknowledge_feedback(
    feedback_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("hr.feedback.update")),
    db: AsyncSession = Depends(get_db),
):
    entry = await _get(db, FeedbackEntry, feedback_id, user)
    if entry.status != "submitted":
        raise ConflictError("Only submitted feedback can be acknowledged")
    entry.status = "acknowledged"
    entry.version += 1
    await _audit(db, user, request, "acknowledge", "FeedbackEntry", entry.id, {"status": "acknowledged"})
    await db.commit()
    await db.refresh(entry)
    return entry


@router.post("/benefit-enrollments", tags=["HR · Benefits"])
async def create_benefit_enrollment(
    payload: BenefitEnrollmentCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.benefitenrollment.create")),
    db: AsyncSession = Depends(get_db),
):
    plan = await _get(db, BenefitPlan, payload.plan_id, user)
    if plan.status != "active":
        raise ConflictError("Benefit plan must be active before enrollment")
    employee = await _employee(db, user, payload.employee_id)
    existing = await db.scalar(
        _scoped(
            select(BenefitEnrollment).where(
                BenefitEnrollment.plan_id == plan.id,
                BenefitEnrollment.employee_id == employee.id,
                BenefitEnrollment.status.in_(("pending", "active")),
            ),
            user,
            BenefitEnrollment.tenant_id,
        )
    )
    if existing is not None:
        raise ConflictError("An active or pending enrollment already exists for this benefit plan")
    enrollment = BenefitEnrollment(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        plan_id=plan.id,
        employee_id=employee.id,
        coverage_start=payload.coverage_start or date.today(),
        coverage_end=payload.coverage_end,
        dependents_json=payload.dependents_json,
        employee_contribution=plan.employee_contribution,
        employer_contribution=plan.employer_contribution,
        notes=payload.notes,
        status="pending",
    )
    db.add(enrollment)
    await db.flush()
    await _audit(db, user, request, "create", "BenefitEnrollment", enrollment.id, payload.model_dump())
    await db.commit()
    await db.refresh(enrollment)
    return enrollment


@router.post("/benefit-enrollments/{enrollment_id}/decision", tags=["HR · Benefits"])
async def decide_benefit_enrollment(
    enrollment_id: UUID,
    payload: BenefitEnrollmentDecisionRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.benefitenrollment.update")),
    db: AsyncSession = Depends(get_db),
):
    enrollment = await _get(db, BenefitEnrollment, enrollment_id, user)
    if payload.action == "approve":
        if enrollment.status != "pending":
            raise ConflictError("Only pending enrollments can be approved")
        enrollment.status = "active"
        enrollment.approved_by_id = user.id
        enrollment.approved_at = _now()
    elif payload.action == "reject":
        if enrollment.status != "pending":
            raise ConflictError("Only pending enrollments can be rejected")
        enrollment.status = "rejected"
    else:
        if enrollment.status != "active":
            raise ConflictError("Only active enrollments can be terminated")
        enrollment.status = "terminated"
        enrollment.terminated_at = _now()
    if payload.notes is not None:
        enrollment.notes = payload.notes
    enrollment.version += 1
    await _audit(db, user, request, payload.action, "BenefitEnrollment", enrollment.id, payload.model_dump())
    await db.commit()
    await db.refresh(enrollment)
    return enrollment


def _claim_number() -> str:
    return f"CLM-{date.today():%Y%m}-{uuid4().hex[:6].upper()}"


async def _create_claim(
    db: AsyncSession,
    user: User,
    payload: ReimbursementClaimCreateRequest,
    employee: Employee,
) -> ReimbursementClaim:
    claim = ReimbursementClaim(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        number=_claim_number(),
        employee_id=employee.id,
        claim_type=payload.claim_type,
        amount=_money(payload.amount),
        expense_date=payload.expense_date,
        description=payload.description,
        receipt_document_id=payload.receipt_document_id,
        status="submitted" if payload.submit else "draft",
    )
    db.add(claim)
    await db.flush()
    return claim


@router.post("/reimbursement-claims", tags=["HR · Benefits"])
async def create_reimbursement_claim(
    payload: ReimbursementClaimCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.reimbursementclaim.create")),
    db: AsyncSession = Depends(get_db),
):
    if payload.employee_id is None:
        raise ValidationError("employee_id is required")
    employee = await _employee(db, user, payload.employee_id)
    claim = await _create_claim(db, user, payload, employee)
    await _audit(db, user, request, "create", "ReimbursementClaim", claim.id, payload.model_dump())
    await db.commit()
    await db.refresh(claim)
    return claim


@router.post("/reimbursement-claims/{claim_id}/submit", tags=["HR · Benefits"])
async def submit_reimbursement_claim(
    claim_id: UUID,
    request: Request,
    user: User = Depends(require_permissions("hr.reimbursementclaim.update")),
    db: AsyncSession = Depends(get_db),
):
    claim = await _get(db, ReimbursementClaim, claim_id, user)
    if claim.status != "draft":
        raise ConflictError("Only draft reimbursement claims can be submitted")
    claim.status = "submitted"
    claim.version += 1
    await _audit(db, user, request, "submit", "ReimbursementClaim", claim.id, {"status": "submitted"})
    await db.commit()
    await db.refresh(claim)
    return claim


@router.post("/reimbursement-claims/{claim_id}/decision", tags=["HR · Benefits"])
async def decide_reimbursement_claim(
    claim_id: UUID,
    payload: ReimbursementDecisionRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.reimbursementclaim.update")),
    db: AsyncSession = Depends(get_db),
):
    claim = await _get(db, ReimbursementClaim, claim_id, user)
    if claim.status != "submitted":
        raise ConflictError("Only submitted reimbursement claims can be approved or rejected")
    if payload.action == "approve":
        claim.status = "approved"
        claim.approved_by_id = user.id
        claim.approved_at = _now()
    else:
        claim.status = "rejected"
        claim.rejection_reason = payload.reason or "Rejected"
    claim.version += 1
    await _audit(db, user, request, payload.action, "ReimbursementClaim", claim.id, payload.model_dump())
    await db.commit()
    await db.refresh(claim)
    return claim


@router.post("/reimbursement-claims/{claim_id}/pay", tags=["HR · Benefits"])
async def pay_reimbursement_claim(
    claim_id: UUID,
    payload: ReimbursementPayRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.reimbursementclaim.update")),
    db: AsyncSession = Depends(get_db),
):
    claim = await _get(db, ReimbursementClaim, claim_id, user)
    if claim.status != "approved":
        raise ConflictError("Only approved reimbursement claims can be paid")
    claim.status = "paid"
    claim.paid_at = _now()
    claim.payment_reference = payload.payment_reference
    claim.version += 1
    await _audit(db, user, request, "pay", "ReimbursementClaim", claim.id, payload.model_dump())
    await db.commit()
    await db.refresh(claim)
    return claim


@router.get("/ess/reimbursements", tags=["HR · ESS"])
async def ess_reimbursements(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    user: User = Depends(require_permissions("hr.ess.use")),
    db: AsyncSession = Depends(get_db),
):
    employee = await _current_employee(db, user)
    stmt = select(ReimbursementClaim).where(
        ReimbursementClaim.tenant_id == employee.tenant_id,
        ReimbursementClaim.employee_id == employee.id,
    )
    total = int(
        (await db.scalar(select(func.count()).select_from(ReimbursementClaim).where(
            ReimbursementClaim.tenant_id == employee.tenant_id,
            ReimbursementClaim.employee_id == employee.id,
        ))) or 0
    )
    rows = list(
        (await db.scalars(stmt.order_by(ReimbursementClaim.created_at.desc()).offset((page - 1) * size).limit(size))).all()
    )
    return _page(rows, total, page, size)


@router.post("/ess/reimbursements", status_code=201, tags=["HR · ESS"])
async def ess_create_reimbursement(
    payload: ReimbursementClaimCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.ess.use")),
    db: AsyncSession = Depends(get_db),
):
    employee = await _current_employee(db, user)
    employee_payload = payload.model_copy(update={"employee_id": employee.id, "submit": True})
    claim = await _create_claim(db, user, employee_payload, employee)
    await _audit(db, user, request, "create", "ReimbursementClaim", claim.id, employee_payload.model_dump())
    await db.commit()
    await db.refresh(claim)
    return claim


@router.get("/ess/goals", tags=["HR · ESS"])
async def ess_goals(
    user: User = Depends(require_permissions("hr.ess.use")),
    db: AsyncSession = Depends(get_db),
):
    employee = await _current_employee(db, user)
    stmt = select(Goal).where(
        Goal.tenant_id == employee.tenant_id,
        Goal.employee_id == employee.id,
    ).order_by(Goal.due_date.asc().nullslast(), Goal.created_at.desc())
    return {"items": list((await db.scalars(stmt)).all()), "total": 0}


@router.get("/ess/learning", tags=["HR · ESS"])
async def ess_learning(
    user: User = Depends(require_permissions("hr.ess.use")),
    db: AsyncSession = Depends(get_db),
):
    employee = await _current_employee(db, user)
    stmt = select(CourseAssignment).where(
        CourseAssignment.tenant_id == employee.tenant_id,
        CourseAssignment.employee_id == employee.id,
    ).order_by(CourseAssignment.due_date.asc().nullslast())
    assignments = list((await db.scalars(stmt)).all())
    return {"items": assignments, "total": len(assignments)}


@router.get("/ess/benefits", tags=["HR · ESS"])
async def ess_benefits(
    user: User = Depends(require_permissions("hr.ess.use")),
    db: AsyncSession = Depends(get_db),
):
    employee = await _current_employee(db, user)
    stmt = select(BenefitEnrollment).where(
        BenefitEnrollment.tenant_id == employee.tenant_id,
        BenefitEnrollment.employee_id == employee.id,
    ).order_by(BenefitEnrollment.created_at.desc())
    enrollments = list((await db.scalars(stmt)).all())
    return {"items": enrollments, "total": len(enrollments)}


@router.post("/employee-loans", status_code=201, tags=["HR · Benefits"])
async def create_employee_loan(
    payload: EmployeeLoanCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.employeeloan.create")),
    db: AsyncSession = Depends(get_db),
):
    await _employee(db, user, payload.employee_id)
    principal = _money(payload.principal)
    installment_amount = _money(principal / payload.installment_count)
    loan = EmployeeLoan(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        employee_id=payload.employee_id,
        loan_type=payload.loan_type,
        principal=principal,
        installment_count=payload.installment_count,
        installment_amount=installment_amount,
        repaid_amount=Decimal("0.00"),
        purpose=payload.purpose,
        status="requested",
    )
    db.add(loan)
    await db.flush()
    await _audit(db, user, request, "create", "EmployeeLoan", loan.id, payload.model_dump())
    await db.commit()
    await db.refresh(loan)
    return loan


@router.post("/employee-loans/{loan_id}/decision", tags=["HR · Benefits"])
async def decide_employee_loan(
    loan_id: UUID,
    payload: EmployeeLoanDecisionRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.employeeloan.update")),
    db: AsyncSession = Depends(get_db),
):
    loan = await _get(db, EmployeeLoan, loan_id, user)
    if payload.action == "approve":
        if loan.status != "requested":
            raise ConflictError("Only requested loans can be approved")
        loan.status = "approved"
        loan.approved_by_id = user.id
        loan.approved_at = _now()
    elif payload.action == "reject":
        if loan.status != "requested":
            raise ConflictError("Only requested loans can be rejected")
        loan.status = "rejected"
    elif payload.action == "disburse":
        if loan.status != "approved":
            raise ConflictError("Only approved loans can be disbursed")
        loan.status = "active"
        loan.disbursed_at = date.today()
    else:
        if loan.status != "active":
            raise ConflictError("Only active loans can be closed")
        loan.status = "closed"
        loan.closed_at = _now()
    if payload.notes is not None:
        loan.notes = payload.notes
    loan.version += 1
    await _audit(db, user, request, payload.action, "EmployeeLoan", loan.id, payload.model_dump())
    await db.commit()
    await db.refresh(loan)
    return loan


@router.post("/employee-loans/{loan_id}/repayment", tags=["HR · Benefits"])
async def repay_employee_loan(
    loan_id: UUID,
    payload: EmployeeLoanRepaymentRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.employeeloan.update")),
    db: AsyncSession = Depends(get_db),
):
    loan = await _get(db, EmployeeLoan, loan_id, user)
    if loan.status != "active":
        raise ConflictError("Only active loans accept repayments")
    amount = _money(payload.amount)
    outstanding = _money(loan.principal - loan.repaid_amount)
    if amount > outstanding:
        raise ValidationError("Repayment amount exceeds outstanding loan balance")
    loan.repaid_amount = _money(loan.repaid_amount + amount)
    if loan.repaid_amount >= loan.principal:
        loan.status = "closed"
        loan.closed_at = _now()
    loan.version += 1
    await _audit(db, user, request, "repayment", "EmployeeLoan", loan.id, payload.model_dump())
    await db.commit()
    await db.refresh(loan)
    return loan


@router.post("/course-assignments", status_code=201, tags=["HR · Learning"])
async def assign_course(
    payload: CourseAssignmentCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.courseassignment.create")),
    db: AsyncSession = Depends(get_db),
):
    course = await _get(db, Course, payload.course_id, user)
    if course.status != "published":
        raise ConflictError("Only published courses can be assigned")
    employees = [await _employee(db, user, employee_id) for employee_id in set(payload.employee_ids)]
    created: list[CourseAssignment] = []
    for employee in employees:
        assignment = CourseAssignment(
            tenant_id=user.tenant_id,
            created_by_id=user.id,
            course_id=course.id,
            employee_id=employee.id,
            assigned_at=_now(),
            due_date=payload.due_date,
            status="assigned",
            progress=0,
            notes=payload.notes,
        )
        db.add(assignment)
        created.append(assignment)
    await db.flush()
    await _audit(
        db,
        user,
        request,
        "assign",
        "CourseAssignment",
        course.id,
        {"course_id": str(course.id), "employee_ids": [str(e.id) for e in employees]},
    )
    await db.commit()
    for assignment in created:
        await db.refresh(assignment)
    return {"created": len(created), "items": created}


@router.post("/course-assignments/{assignment_id}/progress", tags=["HR · Learning"])
async def update_course_progress(
    assignment_id: UUID,
    payload: CourseProgressRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.courseassignment.update")),
    db: AsyncSession = Depends(get_db),
):
    assignment = await _get(db, CourseAssignment, assignment_id, user)
    if assignment.status == "cancelled":
        raise ConflictError("Cancelled course assignments cannot be updated")
    assignment.progress = payload.progress
    if payload.score is not None:
        assignment.score = payload.score
    if payload.certificate_reference is not None:
        assignment.certificate_reference = payload.certificate_reference
    if payload.certified_until is not None:
        assignment.certified_until = payload.certified_until
    if payload.notes is not None:
        assignment.notes = payload.notes
    if payload.complete or payload.progress >= 100:
        assignment.progress = 100
        assignment.status = "completed"
        assignment.completed_at = _now()
    elif payload.progress > 0:
        assignment.status = "in_progress"
    assignment.version += 1
    await _audit(db, user, request, "progress", "CourseAssignment", assignment.id, payload.model_dump())
    await db.commit()
    await db.refresh(assignment)
    return assignment


@router.get("/learning/compliance-summary", tags=["HR · Learning"])
async def learning_compliance_summary(
    user: User = Depends(require_permissions("hr.course.read")),
    db: AsyncSession = Depends(get_db),
):
    courses = list(
        (
            await db.scalars(
                _scoped(
                    select(Course).where(Course.mandatory.is_(True), Course.status == "published"),
                    user,
                    Course.tenant_id,
                ).order_by(Course.title)
            )
        ).all()
    )
    today = date.today()
    items: list[dict[str, Any]] = []
    total_assigned = 0
    total_completed = 0
    for course in courses:
        assignments = list(
            (
                await db.scalars(
                    _scoped(
                        select(CourseAssignment).where(CourseAssignment.course_id == course.id),
                        user,
                        CourseAssignment.tenant_id,
                    )
                )
            ).all()
        )
        assigned = len(assignments)
        completed = sum(1 for item in assignments if item.status == "completed" and (not item.certified_until or item.certified_until >= today))
        overdue = sum(
            1
            for item in assignments
            if item.status != "completed"
            and item.due_date is not None
            and item.due_date < today
        )
        total_assigned += assigned
        total_completed += completed
        items.append(
            {
                "course_id": str(course.id),
                "code": course.code,
                "title": course.title,
                "category": course.category,
                "validity_months": course.validity_months,
                "assigned": assigned,
                "completed": completed,
                "overdue": overdue,
                "completion_rate": round((completed / assigned) * 100, 2) if assigned else 0.0,
            }
        )
    return {
        "items": items,
        "mandatory_courses": len(courses),
        "assigned": total_assigned,
        "completed": total_completed,
        "completion_rate": round((total_completed / total_assigned) * 100, 2) if total_assigned else 0.0,
    }


@router.post("/employee-cases", status_code=201, tags=["HR · Employee Relations"])
async def create_employee_case(
    payload: EmployeeCaseCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.employeecase.create")),
    db: AsyncSession = Depends(get_db),
):
    if payload.complainant_employee_id is not None:
        await _employee(db, user, payload.complainant_employee_id)
    if payload.subject_employee_id is not None:
        await _employee(db, user, payload.subject_employee_id)
    case = EmployeeCase(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        number=f"CASE-{date.today().year}-{uuid4().hex[:6].upper()}",
        case_type=payload.case_type,
        title=payload.title,
        description=payload.description,
        complainant_employee_id=payload.complainant_employee_id,
        subject_employee_id=payload.subject_employee_id,
        filed_by_id=user.id,
        assigned_to_id=payload.assigned_to_id,
        confidentiality=payload.confidentiality,
        priority=payload.priority,
        status="open",
        filed_at=_now(),
        due_date=payload.due_date,
    )
    db.add(case)
    await db.flush()
    await _audit(db, user, request, "create", "EmployeeCase", case.id, payload.model_dump())
    await db.commit()
    await db.refresh(case)
    return case


@router.post("/employee-cases/{case_id}/actions", status_code=201, tags=["HR · Employee Relations"])
async def add_case_action(
    case_id: UUID,
    payload: CaseActionCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.caseaction.create")),
    db: AsyncSession = Depends(get_db),
):
    case = await _get(db, EmployeeCase, case_id, user)
    if case.status == "closed":
        raise ConflictError("Closed cases do not accept new actions")
    action = CaseAction(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        case_id=case.id,
        action_type=payload.action_type,
        notes=payload.notes,
        action_date=payload.action_date or _now(),
        actor_id=user.id,
        document_id=payload.document_id,
        outcome=payload.outcome,
    )
    db.add(action)
    if case.status == "open":
        case.status = "investigating"
    case.version += 1
    await db.flush()
    await _audit(db, user, request, "add_action", "EmployeeCase", case.id, payload.model_dump())
    await db.commit()
    await db.refresh(action)
    return action


@router.post("/employee-cases/{case_id}/assign", tags=["HR · Employee Relations"])
async def assign_case(
    case_id: UUID,
    payload: CaseAssignRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.employeecase.update")),
    db: AsyncSession = Depends(get_db),
):
    case = await _get(db, EmployeeCase, case_id, user)
    if case.status == "closed":
        raise ConflictError("Closed cases cannot be reassigned")
    data = payload.model_dump(exclude_unset=True)
    if "assigned_to_id" in data and data["assigned_to_id"] is not None:
        assignee = await db.get(User, data["assigned_to_id"])
        if assignee is None or (not user.is_superuser and user.tenant_id and assignee.tenant_id != user.tenant_id):
            raise ValidationError("Assignee not found in this tenant")
        case.assigned_to_id = data["assigned_to_id"]
    if "priority" in data and data["priority"] is not None:
        case.priority = data["priority"]
    case.version += 1
    await _audit(db, user, request, "assign", "EmployeeCase", case.id, data)
    await db.commit()
    await db.refresh(case)
    return case


@router.post("/employee-cases/{case_id}/close", tags=["HR · Employee Relations"])
async def close_employee_case(
    case_id: UUID,
    payload: CaseCloseRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.caseaction.create")),
    db: AsyncSession = Depends(get_db),
):
    case = await _get(db, EmployeeCase, case_id, user)
    if case.status == "closed":
        raise ConflictError("Case is already closed")
    case.status = payload.status
    if payload.findings is not None:
        case.findings = payload.findings
    if payload.resolution is not None:
        case.resolution = payload.resolution
    now = _now()
    case.resolved_at = now
    if payload.status == "closed":
        case.closed_at = now
    case.version += 1
    await _audit(db, user, request, payload.status, "EmployeeCase", case.id, payload.model_dump())
    await db.commit()
    await db.refresh(case)
    return case


@router.post("/headcount-plans", status_code=201, tags=["HR · Workforce"])
async def create_headcount_plan(
    payload: HeadcountPlanCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.headcountplan.create")),
    db: AsyncSession = Depends(get_db),
):
    data = payload.model_dump()
    data["owner_id"] = data.get("owner_id") or user.id
    plan = HeadcountPlan(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        status="draft",
        version=1,
        **data,
    )
    db.add(plan)
    await db.flush()
    await _audit(db, user, request, "create", "HeadcountPlan", plan.id, payload.model_dump())
    await db.commit()
    await db.refresh(plan)
    return plan


@router.patch("/headcount-plans/{plan_id}", tags=["HR · Workforce"])
async def update_headcount_plan(
    plan_id: UUID,
    payload: HeadcountPlanUpdateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.headcountplan.update")),
    db: AsyncSession = Depends(get_db),
):
    plan = await _get(db, HeadcountPlan, plan_id, user)
    if plan.status in ("active", "closed"):
        raise ConflictError("Active or closed headcount plans cannot be edited")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(plan, field, value)
    plan.version += 1
    await _audit(db, user, request, "update", "HeadcountPlan", plan.id, payload.model_dump(exclude_unset=True))
    await db.commit()
    await db.refresh(plan)
    return plan


@router.post("/headcount-plans/{plan_id}/decision", tags=["HR · Workforce"])
async def decide_headcount_plan(
    plan_id: UUID,
    payload: HeadcountPlanDecisionRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.headcountplan.update")),
    db: AsyncSession = Depends(get_db),
):
    plan = await _get(db, HeadcountPlan, plan_id, user)
    transitions = {
        ("draft", "approve"): "approved",
        ("approved", "activate"): "active",
        ("approved", "close"): "closed",
        ("active", "close"): "closed",
    }
    next_status = transitions.get((plan.status, payload.action))
    if next_status is None:
        raise ConflictError(f"Illegal HeadcountPlan transition: {plan.status} --{payload.action}-->")
    plan.status = next_status
    if payload.action == "approve":
        plan.approved_by_id = user.id
        plan.approved_at = _now()
    if payload.notes is not None:
        plan.notes = payload.notes
    plan.version += 1
    await _audit(db, user, request, payload.action, "HeadcountPlan", plan.id, payload.model_dump())
    await db.commit()
    await db.refresh(plan)
    return plan


@router.post("/succession-plans", status_code=201, tags=["HR · Workforce"])
async def create_succession_plan(
    payload: SuccessionPlanCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.successionplan.create")),
    db: AsyncSession = Depends(get_db),
):
    if payload.position_id is not None:
        await _get(db, Position, payload.position_id, user)
    if payload.incumbent_employee_id is not None:
        await _employee(db, user, payload.incumbent_employee_id)
    plan = SuccessionPlan(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        status="draft",
        version=1,
        **payload.model_dump(),
    )
    db.add(plan)
    await db.flush()
    await _audit(db, user, request, "create", "SuccessionPlan", plan.id, payload.model_dump())
    await db.commit()
    await db.refresh(plan)
    return plan


@router.post("/succession-plans/{plan_id}/decision", tags=["HR · Workforce"])
async def decide_succession_plan(
    plan_id: UUID,
    payload: SuccessionPlanDecisionRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.successionplan.update")),
    db: AsyncSession = Depends(get_db),
):
    plan = await _get(db, SuccessionPlan, plan_id, user)
    transitions = {("draft", "activate"): "active", ("active", "close"): "closed"}
    next_status = transitions.get((plan.status, payload.action))
    if next_status is None:
        raise ConflictError(f"Illegal SuccessionPlan transition: {plan.status} --{payload.action}-->")
    plan.status = next_status
    if payload.action == "activate":
        plan.approved_by_id = user.id
        plan.approved_at = _now()
    if payload.notes is not None:
        plan.notes = payload.notes
    plan.version += 1
    await _audit(db, user, request, payload.action, "SuccessionPlan", plan.id, payload.model_dump())
    await db.commit()
    await db.refresh(plan)
    return plan


@router.post("/succession-plans/{plan_id}/candidates", status_code=201, tags=["HR · Workforce"])
async def add_succession_candidate(
    plan_id: UUID,
    payload: SuccessionCandidateCreateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.successioncandidate.create")),
    db: AsyncSession = Depends(get_db),
):
    plan = await _get(db, SuccessionPlan, plan_id, user)
    if plan.status == "closed":
        raise ConflictError("Closed succession plans cannot accept candidates")
    await _employee(db, user, payload.employee_id)
    duplicate = await db.scalar(
        _scoped(
            select(SuccessionCandidate).where(
                SuccessionCandidate.plan_id == plan.id,
                SuccessionCandidate.employee_id == payload.employee_id,
            ),
            user,
            SuccessionCandidate.tenant_id,
        )
    )
    if duplicate is not None:
        raise ConflictError("Employee is already a candidate on this succession plan")
    candidate = SuccessionCandidate(
        tenant_id=user.tenant_id,
        created_by_id=user.id,
        plan_id=plan.id,
        status="active",
        version=1,
        **payload.model_dump(),
    )
    db.add(candidate)
    await db.flush()
    await _audit(db, user, request, "add_candidate", "SuccessionPlan", plan.id, payload.model_dump())
    await db.commit()
    await db.refresh(candidate)
    return candidate


@router.patch("/succession-candidates/{candidate_id}", tags=["HR · Workforce"])
async def update_succession_candidate(
    candidate_id: UUID,
    payload: SuccessionCandidateUpdateRequest,
    request: Request,
    user: User = Depends(require_permissions("hr.successioncandidate.update")),
    db: AsyncSession = Depends(get_db),
):
    candidate = await _get(db, SuccessionCandidate, candidate_id, user)
    plan = await _get(db, SuccessionPlan, candidate.plan_id, user)
    if plan.status == "closed":
        raise ConflictError("Closed succession plans cannot be updated")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(candidate, field, value)
    candidate.version += 1
    await _audit(db, user, request, "update", "SuccessionCandidate", candidate.id, payload.model_dump(exclude_unset=True))
    await db.commit()
    await db.refresh(candidate)
    return candidate


@router.get("/compensation/benchmarks/analysis", tags=["HR · Compensation"])
async def compensation_benchmark_analysis(
    employee_id: UUID,
    user: User = Depends(require_permissions("hr.compensationbenchmark.read")),
    db: AsyncSession = Depends(get_db),
):
    employee = await _employee(db, user, employee_id)
    position = None
    if employee.position_code:
        position = await db.scalar(
            _scoped(
                select(Position).where(Position.code == employee.position_code),
                user,
                Position.tenant_id,
            )
        )
    job_family = position.job_family if position is not None else None
    grade = employee.grade or (position.grade if position is not None else None)
    location = employee.work_location or (position.work_location if position is not None else None)
    benchmarks = list(
        (
            await db.scalars(
                _scoped(
                    select(CompensationBenchmark).where(CompensationBenchmark.status == "active"),
                    user,
                    CompensationBenchmark.tenant_id,
                ).order_by(CompensationBenchmark.effective_date.desc().nullslast())
            )
        ).all()
    )

    def _score(benchmark: CompensationBenchmark) -> int:
        score = 0
        if job_family and benchmark.job_family == job_family:
            score += 4
        if grade and benchmark.grade and benchmark.grade == grade:
            score += 2
        if location and benchmark.location and benchmark.location == location:
            score += 1
        return score

    candidates = [benchmark for benchmark in benchmarks if _score(benchmark) > 0]
    if not candidates and benchmarks:
        candidates = benchmarks
    benchmark = max(candidates, key=_score) if candidates else None
    salary = Decimal(employee.salary or 0)
    p25 = benchmark.p25 if benchmark is not None else None
    p50 = benchmark.p50 if benchmark is not None else None
    p75 = benchmark.p75 if benchmark is not None else None
    compa_ratio = float(salary / p50) if p50 and p50 > 0 else None
    range_position = (
        float((salary - p25) / (p75 - p25)) if p25 is not None and p75 is not None and p75 > p25 else None
    )
    if p25 is not None and salary < p25:
        assessment = "below_range"
    elif p75 is not None and salary > p75:
        assessment = "above_range"
    elif p25 is not None or p75 is not None:
        assessment = "in_range"
    else:
        assessment = "unbenchmarked"
    return {
        "employee_id": str(employee.id),
        "employee_code": employee.employee_code,
        "salary": float(salary),
        "job_family": job_family,
        "grade": grade,
        "location": location,
        "benchmark": (
            {
                "id": str(benchmark.id),
                "job_family": benchmark.job_family,
                "grade": benchmark.grade,
                "location": benchmark.location,
                "source": benchmark.source,
                "currency": benchmark.currency,
                "p25": float(benchmark.p25) if benchmark.p25 is not None else None,
                "p50": float(benchmark.p50) if benchmark.p50 is not None else None,
                "p75": float(benchmark.p75) if benchmark.p75 is not None else None,
                "p90": float(benchmark.p90) if benchmark.p90 is not None else None,
                "effective_date": benchmark.effective_date.isoformat() if benchmark.effective_date else None,
            }
            if benchmark is not None
            else None
        ),
        "compa_ratio": round(compa_ratio, 4) if compa_ratio is not None else None,
        "range_position": round(range_position, 4) if range_position is not None else None,
        "assessment": assessment,
    }


@router.get("/analytics/summary", tags=["HR · Analytics"])
async def analytics_summary(
    user: User = Depends(require_permissions("hr.analytics.read")),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = user.tenant_id

    async def _count(stmt) -> int:
        return int((await db.scalar(stmt)) or 0)

    total_employees = await _count(
        _scoped(select(func.count()).select_from(Employee), user, Employee.tenant_id)
    )
    active_employees = await _count(
        _scoped(
            select(func.count()).select_from(Employee).where(Employee.status == "active"),
            user,
            Employee.tenant_id,
        )
    )
    active_goals = await _count(
        _scoped(
            select(func.count()).select_from(Goal).where(Goal.status == "active"),
            user,
            Goal.tenant_id,
        )
    )
    avg_goal_progress = await db.scalar(
        _scoped(select(func.avg(Goal.progress)).where(Goal.status == "active"), user, Goal.tenant_id)
    )
    review_status_rows = (
        await db.execute(
            _scoped(
                select(PerformanceReview.status, func.count()).group_by(PerformanceReview.status),
                user,
                PerformanceReview.tenant_id,
            )
        )
    ).all()
    review_status = {status: int(count) for status, count in review_status_rows}
    total_reviews = sum(review_status.values())
    completed_reviews = review_status.get("completed", 0)
    submitted_feedback = await _count(
        _scoped(
            select(func.count()).select_from(FeedbackEntry).where(FeedbackEntry.status.in_(("submitted", "acknowledged"))),
            user,
            FeedbackEntry.tenant_id,
        )
    )
    active_benefit_plans = await _count(
        _scoped(
            select(func.count()).select_from(BenefitPlan).where(BenefitPlan.status == "active"),
            user,
            BenefitPlan.tenant_id,
        )
    )
    active_enrollments = await _count(
        _scoped(
            select(func.count()).select_from(BenefitEnrollment).where(BenefitEnrollment.status == "active"),
            user,
            BenefitEnrollment.tenant_id,
        )
    )
    pending_claims = await _count(
        _scoped(
            select(func.count()).select_from(ReimbursementClaim).where(ReimbursementClaim.status == "submitted"),
            user,
            ReimbursementClaim.tenant_id,
        )
    )
    pending_claim_amount = await db.scalar(
        _scoped(
            select(func.coalesce(func.sum(ReimbursementClaim.amount), 0)).where(
                ReimbursementClaim.status == "submitted"
            ),
            user,
            ReimbursementClaim.tenant_id,
        )
    )
    active_loans = await _count(
        _scoped(
            select(func.count()).select_from(EmployeeLoan).where(EmployeeLoan.status == "active"),
            user,
            EmployeeLoan.tenant_id,
        )
    )
    loan_outstanding = await db.scalar(
        _scoped(
            select(func.coalesce(func.sum(EmployeeLoan.principal - EmployeeLoan.repaid_amount), 0)).where(
                EmployeeLoan.status == "active"
            ),
            user,
            EmployeeLoan.tenant_id,
        )
    )
    mandatory_courses = await _count(
        _scoped(
            select(func.count()).select_from(Course).where(
                Course.mandatory.is_(True), Course.status == "published"
            ),
            user,
            Course.tenant_id,
        )
    )
    completed_assignments = await _count(
        _scoped(
            select(func.count()).select_from(CourseAssignment).where(CourseAssignment.status == "completed"),
            user,
            CourseAssignment.tenant_id,
        )
    )
    total_assignments = await _count(
        _scoped(select(func.count()).select_from(CourseAssignment), user, CourseAssignment.tenant_id)
    )
    case_status_rows = (
        await db.execute(
            _scoped(
                select(EmployeeCase.status, func.count()).group_by(EmployeeCase.status),
                user,
                EmployeeCase.tenant_id,
            )
        )
    ).all()
    case_status = {status: int(count) for status, count in case_status_rows}
    open_cases = sum(count for status, count in case_status.items() if status in ("open", "investigating"))
    planned_headcount = await db.scalar(
        _scoped(
            select(func.coalesce(func.sum(HeadcountPlan.planned_headcount), 0)).where(
                HeadcountPlan.status.in_(("approved", "active"))
            ),
            user,
            HeadcountPlan.tenant_id,
        )
    )
    planned_current = await db.scalar(
        _scoped(
            select(func.coalesce(func.sum(HeadcountPlan.current_headcount), 0)).where(
                HeadcountPlan.status.in_(("approved", "active"))
            ),
            user,
            HeadcountPlan.tenant_id,
        )
    )
    active_succession = await _count(
        _scoped(
            select(func.count()).select_from(SuccessionPlan).where(SuccessionPlan.status == "active"),
            user,
            SuccessionPlan.tenant_id,
        )
    )
    ready_now = await _count(
        _scoped(
            select(func.count()).select_from(SuccessionCandidate).where(
                SuccessionCandidate.status == "active", SuccessionCandidate.readiness == "ready_now"
            ),
            user,
            SuccessionCandidate.tenant_id,
        )
    )
    active_benchmarks = await _count(
        _scoped(
            select(func.count()).select_from(CompensationBenchmark).where(
                CompensationBenchmark.status == "active"
            ),
            user,
            CompensationBenchmark.tenant_id,
        )
    )
    return {
        "tenant_id": str(tenant_id) if tenant_id else None,
        "workforce": {
            "total_employees": total_employees,
            "active_employees": active_employees,
            "active_goals": active_goals,
            "avg_goal_progress": round(float(avg_goal_progress), 2) if avg_goal_progress is not None else 0.0,
            "planned_headcount": int(planned_headcount or 0),
            "planned_current_headcount": int(planned_current or 0),
        },
        "performance": {
            "reviews_by_status": review_status,
            "total_reviews": total_reviews,
            "completion_rate": round((completed_reviews / total_reviews) * 100, 2) if total_reviews else 0.0,
            "submitted_feedback": submitted_feedback,
        },
        "benefits": {
            "active_plans": active_benefit_plans,
            "active_enrollments": active_enrollments,
            "pending_claims": pending_claims,
            "pending_claim_amount": float(pending_claim_amount or 0),
            "active_loans": active_loans,
            "loan_outstanding": float(loan_outstanding or 0),
        },
        "learning": {
            "mandatory_courses": mandatory_courses,
            "total_assignments": total_assignments,
            "completed_assignments": completed_assignments,
            "completion_rate": round((completed_assignments / total_assignments) * 100, 2)
            if total_assignments
            else 0.0,
        },
        "employee_relations": {
            "cases_by_status": case_status,
            "open_cases": open_cases,
        },
        "workforce_planning": {
            "active_succession_plans": active_succession,
            "ready_now_candidates": ready_now,
            "active_benchmarks": active_benchmarks,
        },
    }


def _csv_response(filename: str, headers: list[str], rows: list[list[Any]]) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/analytics/export", tags=["HR · Analytics"])
async def analytics_export(
    dataset: str = Query(..., pattern="^(employees|performance|learning|benefits|cases|compensation)$"),
    user: User = Depends(require_permissions("hr.analytics.export")),
    db: AsyncSession = Depends(get_db),
):
    employees = list(
        (
            await db.scalars(
                _scoped(select(Employee).order_by(Employee.employee_code), user, Employee.tenant_id)
            )
        ).all()
    )
    employee_map = {employee.id: employee for employee in employees}
    if dataset == "employees":
        headers = [
            "employee_code", "first_name", "last_name", "status", "department_id",
            "designation", "position_code", "grade", "work_location", "legal_entity",
        ]
        rows = [
            [
                e.employee_code, e.first_name, e.last_name, e.status, e.department_id,
                e.designation, e.position_code, e.grade, e.work_location, e.legal_entity,
            ]
            for e in employees
        ]
    elif dataset == "performance":
        cycles = {
            cycle.id: cycle
            for cycle in (
                await db.scalars(_scoped(select(ReviewCycle), user, ReviewCycle.tenant_id))
            ).all()
        }
        reviews = list(
            (
                await db.scalars(
                    _scoped(select(PerformanceReview).order_by(PerformanceReview.created_at), user, PerformanceReview.tenant_id)
                )
            ).all()
        )
        headers = ["cycle", "employee_code", "employee_name", "status", "overall_rating", "completed_at"]
        rows = []
        for review in reviews:
            employee = employee_map.get(review.employee_id)
            cycle = cycles.get(review.review_cycle_id)
            rows.append([
                cycle.name if cycle else review.review_cycle_id,
                employee.employee_code if employee else review.employee_id,
                " ".join(part for part in (employee.first_name, employee.last_name) if part) if employee else "",
                review.status,
                review.overall_rating,
                review.completed_at,
            ])
    elif dataset == "learning":
        courses = {
            course.id: course
            for course in (await db.scalars(_scoped(select(Course), user, Course.tenant_id))).all()
        }
        assignments = list(
            (
                await db.scalars(
                    _scoped(select(CourseAssignment).order_by(CourseAssignment.created_at), user, CourseAssignment.tenant_id)
                )
            ).all()
        )
        headers = [
            "course_code", "course_title", "employee_code", "employee_name", "status",
            "progress", "score", "due_date", "completed_at", "certified_until",
        ]
        rows = []
        for assignment in assignments:
            course = courses.get(assignment.course_id)
            employee = employee_map.get(assignment.employee_id)
            rows.append([
                course.code if course else assignment.course_id,
                course.title if course else "",
                employee.employee_code if employee else assignment.employee_id,
                " ".join(part for part in (employee.first_name, employee.last_name) if part) if employee else "",
                assignment.status,
                assignment.progress,
                assignment.score,
                assignment.due_date,
                assignment.completed_at,
                assignment.certified_until,
            ])
    elif dataset == "benefits":
        plans = {
            plan.id: plan
            for plan in (await db.scalars(_scoped(select(BenefitPlan), user, BenefitPlan.tenant_id))).all()
        }
        enrollments = list(
            (
                await db.scalars(
                    _scoped(select(BenefitEnrollment).order_by(BenefitEnrollment.created_at), user, BenefitEnrollment.tenant_id)
                )
            ).all()
        )
        headers = [
            "plan_code", "plan_name", "employee_code", "employee_name", "status",
            "coverage_start", "coverage_end", "employee_contribution", "employer_contribution",
        ]
        rows = []
        for enrollment in enrollments:
            plan = plans.get(enrollment.plan_id)
            employee = employee_map.get(enrollment.employee_id)
            rows.append([
                plan.code if plan else enrollment.plan_id,
                plan.name if plan else "",
                employee.employee_code if employee else enrollment.employee_id,
                " ".join(part for part in (employee.first_name, employee.last_name) if part) if employee else "",
                enrollment.status,
                enrollment.coverage_start,
                enrollment.coverage_end,
                enrollment.employee_contribution,
                enrollment.employer_contribution,
            ])
    elif dataset == "cases":
        cases = list(
            (
                await db.scalars(
                    _scoped(select(EmployeeCase).order_by(EmployeeCase.created_at), user, EmployeeCase.tenant_id)
                )
            ).all()
        )
        headers = [
            "number", "case_type", "title", "status", "confidentiality", "priority",
            "filed_at", "due_date", "resolved_at", "closed_at",
        ]
        rows = [
            [
                case.number, case.case_type, case.title, case.status, case.confidentiality,
                case.priority, case.filed_at, case.due_date, case.resolved_at, case.closed_at,
            ]
            for case in cases
        ]
    else:
        benchmarks = list(
            (
                await db.scalars(
                    _scoped(select(CompensationBenchmark).order_by(CompensationBenchmark.job_family), user, CompensationBenchmark.tenant_id)
                )
            ).all()
        )
        headers = [
            "job_family", "grade", "location", "source", "currency",
            "p25", "p50", "p75", "p90", "effective_date", "status",
        ]
        rows = [
            [
                b.job_family, b.grade, b.location, b.source, b.currency,
                b.p25, b.p50, b.p75, b.p90, b.effective_date, b.status,
            ]
            for b in benchmarks
        ]
    return _csv_response(f"hr-{dataset}.csv", headers, rows)
