from app.core.exceptions import ConflictError

STATE_TRANSITIONS: dict[str, dict[tuple[str, str], str]] = {
    "Employee": {
        ("draft", "activate"): "active",
        ("active", "place_on_leave"): "on_leave",
        ("on_leave", "return"): "active",
        ("active", "notice"): "notice_period",
        ("notice_period", "exit"): "exited",
        ("exited", "rehire"): "draft",
    },
    "Attendance": {
        ("missing", "import_punch"): "punched",
        ("punched", "reconcile"): "present",
        ("punched", "exception"): "exception",
        ("exception", "resolve"): "resolved",
        ("resolved", "recompute"): "resolved",
    },
    "LeaveRequest": {
        ("draft", "submit"): "pending",
        ("pending", "approve"): "approved",
        ("pending", "reject"): "rejected",
        ("pending", "cancel"): "cancelled",
        ("approved", "consume"): "consumed",
        ("approved", "cancel"): "cancelled",
    },
    "PayrollRun": {
        ("draft", "generate"): "generating",
        ("generating", "fail"): "draft",
        ("generating", "review"): "review",
        ("review", "revert"): "draft",
        ("review", "finalize"): "processed",
        ("processed", "pay"): "paid",
        ("processed", "close"): "closed",
        ("paid", "close"): "closed",
    },
    "Payslip": {
        ("generated", "review"): "reviewed",
        ("reviewed", "finalize"): "posted",
        ("posted", "pay"): "paid",
        ("posted", "void"): "void",
        ("paid", "void"): "void",
        ("generated", "void"): "void",
        ("reviewed", "void"): "void",
    },
    "ComplianceReport": {
        ("draft", "generate"): "generated",
        ("generated", "review"): "reviewed",
        ("reviewed", "submit"): "submitted",
        ("submitted", "acknowledge"): "acknowledged",
        ("failed", "retry"): "generated",
    },
    "Requisition": {
        ("draft", "submit"): "approval_pending",
        ("approval_pending", "approve"): "approved",
        ("approval_pending", "reject"): "rejected",
        ("approved", "publish"): "published",
        ("published", "close"): "closed",
        ("published", "on_hold"): "on_hold",
    },
    "Application": {
        ("sourced", "apply"): "applied",
        ("applied", "screen"): "screening",
        ("screening", "advance"): "interview",
        ("screening", "reject"): "rejected",
        ("interview", "offer"): "offer",
        ("offer", "decline"): "declined",
        ("offer", "expire"): "expired",
        ("offer", "accept"): "accepted",
    },
    "Offer": {
        ("draft", "submit"): "pending_approval",
        ("pending_approval", "approve"): "approved",
        ("pending_approval", "reject"): "rejected",
        ("approved", "send"): "sent",
        ("sent", "decline"): "declined",
        ("sent", "expire"): "expired",
        ("sent", "accept"): "accepted",
    },
}

TERMINAL_STATES = {
    "Employee": {"exited"},
    "LeaveRequest": {"rejected", "cancelled", "consumed"},
    "PayrollRun": {"closed"},
    "Payslip": {"paid", "void"},
    "ComplianceReport": {"acknowledged"},
    "Requisition": {"closed", "rejected"},
    "Application": {"accepted", "declined", "expired", "rejected"},
    "Offer": {"accepted", "declined", "expired", "rejected"},
}


def next_state(entity: str, current: str, event: str) -> str:
    transition = STATE_TRANSITIONS.get(entity, {}).get((current, event))
    if transition is None:
        raise ConflictError(
            f"Illegal {entity} transition: {current} --{event}-->",
            code="hr.invalid_transition",
        )
    return transition


def can_transition(entity: str, current: str, event: str) -> bool:
    return (current, event) in STATE_TRANSITIONS.get(entity, {})
