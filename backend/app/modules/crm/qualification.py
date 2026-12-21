"""Explainable AI qualification, model lifecycle, monitoring and next-best actions."""

import hashlib
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.events import publish
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.crm.models import Deal, Engagement, Lead
from app.modules.crm.qualification_models import (
    QualificationModel,
    QualificationPrediction,
    QualificationRecommendation,
)
from app.modules.crm.scoring import calculate_lead_score
from app.modules.crm.service import require_tenant
from app.modules.identity.models import User

BASELINE_MODEL_VERSION = "rule-v1"
MODEL_TYPE = "logistic_regression"
MIN_TRAIN_SAMPLES = 20
MIN_CLASS_SAMPLES = 5
MIN_FEATURE_COMPLETENESS = 0.4
MAX_MISSING_RATE = 0.8
MIN_CONFIDENCE = 0.55
MODEL_STALE_DAYS = 90
FEATURE_NAMES = [
    "source_fit",
    "has_email",
    "has_phone",
    "has_company",
    "estimated_value",
    "whatsapp_opt_in",
    "engagement_count",
    "recent_activity",
    "inbound_ratio",
    "channel_diversity",
]
SOURCE_FIT = {
    "meta_lead_ads": 1.0,
    "whatsapp": 0.85,
    "referral": 0.75,
    "event": 0.65,
    "website": 0.55,
    "facebook": 0.5,
    "instagram": 0.5,
    "manual": 0.1,
}
LEAKAGE_FIELDS = {
    "status",
    "stage",
    "probability",
    "score",
    "score_grade",
    "score_trend",
    "score_features",
    "won_at",
    "lost_at",
    "closed_at",
    "outcome",
    "is_won",
    "is_lost",
    "deal_stage",
    "deal_probability",
}
CORE_SIGNAL_FIELDS = (
    "email",
    "phone",
    "company_name",
    "estimated_value",
    "engagement",
    "recent_activity",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _grade(score: int) -> str:
    if score >= 80:
        return "A"
    if score >= 60:
        return "B"
    if score >= 40:
        return "C"
    return "D"


def _recency_score(value: Optional[datetime], now: Optional[datetime] = None) -> float:
    if value is None:
        return 0.0
    now = now or _now()
    age = (now - _aware(value)).total_seconds()
    if age <= 7 * 86400:
        return 1.0
    if age <= 30 * 86400:
        return 0.5
    return 0.0


def _value_score(value: Any) -> float:
    try:
        amount = max(float(value or 0), 0.0)
    except (TypeError, ValueError):
        amount = 0.0
    return min(amount / 100000.0, 1.0)


def _source_fit(source: Optional[str]) -> float:
    return SOURCE_FIT.get((source or "manual").lower(), 0.2)


async def _engagement_map(
    db: AsyncSession, tenant_id: UUID, lead_ids: list[UUID]
) -> dict[UUID, dict[str, Any]]:
    result: dict[UUID, dict[str, Any]] = {}
    if not lead_ids:
        return result
    rows = list(
        (
            await db.scalars(
                select(Engagement).where(
                    Engagement.tenant_id == tenant_id,
                    Engagement.lead_id.in_(lead_ids),
                )
            )
        ).all()
    )
    for engagement in rows:
        if engagement.lead_id is None:
            continue
        row = result.setdefault(
            engagement.lead_id,
            {"count": 0, "inbound": 0, "channels": set(), "last": None},
        )
        row["count"] += 1
        if (engagement.direction or "").lower() == "inbound":
            row["inbound"] += 1
        if engagement.channel:
            row["channels"].add(engagement.channel.lower())
        occurred = _aware(engagement.occurred_at)
        if occurred and (row["last"] is None or occurred > row["last"]):
            row["last"] = occurred
    return result


def _evidence_point(
    component: str, signal: str, value: Any, points: float, source: str
) -> dict[str, Any]:
    return {
        "component": component,
        "signal": signal,
        "value": value,
        "points": round(float(points), 4),
        "source": source,
    }


def build_evidence(lead: Lead, engagement: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    engagement = engagement or {}
    source_fit = _source_fit(lead.source)
    has_email = 1.0 if lead.email else 0.0
    has_phone = 1.0 if lead.phone else 0.0
    has_company = 1.0 if lead.company_name else 0.0
    value_score = _value_score(lead.estimated_value)
    opt_in = 1.0 if lead.whatsapp_opt_in else 0.0

    recorded_count = int(engagement.get("count") or 0)
    total_count = max(int(lead.engagement_count or 0), recorded_count)
    channels = engagement.get("channels") or set()
    last_activity = _aware(lead.last_activity_at)
    engagement_last = engagement.get("last")
    if engagement_last and (last_activity is None or engagement_last > last_activity):
        last_activity = engagement_last
    recency = _recency_score(last_activity)
    inbound_ratio = 0.0
    if total_count and recorded_count:
        inbound_ratio = min(float(engagement.get("inbound") or 0) / total_count, 1.0)
    channel_diversity = min(len(channels) / 5.0, 1.0)
    engagement_score = min(total_count / 20.0, 1.0)

    features: dict[str, Any] = {
        "source_fit": round(source_fit, 4),
        "has_email": has_email,
        "has_phone": has_phone,
        "has_company": has_company,
        "estimated_value": round(value_score, 4),
        "whatsapp_opt_in": opt_in,
        "engagement_count": round(engagement_score, 4),
        "recent_activity": recency,
        "inbound_ratio": round(inbound_ratio, 4),
        "channel_diversity": round(channel_diversity, 4),
        "source": (lead.source or "manual").lower(),
    }

    fit_points = (
        source_fit * 12
        + has_email * 8
        + has_phone * 6
        + has_company * 6
        + value_score * 8
    )
    intent_points = (
        value_score * 10
        + opt_in * 5
        + engagement_score * 10
        + inbound_ratio * 5
        + channel_diversity * 5
    )
    engagement_points = recency * 10 + engagement_score * 10 + channel_diversity * 5
    total_score = max(0.0, min(100.0, fit_points + intent_points + engagement_points))

    evidence = [
        _evidence_point("fit", "source_fit", lead.source, source_fit * 12, "lead.source"),
        _evidence_point("fit", "email_present", bool(lead.email), has_email * 8, "lead.email"),
        _evidence_point("fit", "phone_present", bool(lead.phone), has_phone * 6, "lead.phone"),
        _evidence_point(
            "fit", "company_present", bool(lead.company_name), has_company * 6, "lead.company_name"
        ),
        _evidence_point(
            "intent",
            "estimated_value",
            str(lead.estimated_value or 0),
            value_score * 18,
            "lead.estimated_value",
        ),
        _evidence_point(
            "intent",
            "whatsapp_opt_in",
            bool(lead.whatsapp_opt_in),
            opt_in * 5,
            "lead.whatsapp_opt_in",
        ),
        _evidence_point(
            "intent",
            "engagement_count",
            total_count,
            engagement_score * 10,
            "lead.engagement_count",
        ),
        _evidence_point(
            "intent",
            "inbound_ratio",
            round(inbound_ratio, 4),
            inbound_ratio * 5,
            "crm_engagements.direction",
        ),
        _evidence_point(
            "engagement",
            "recent_activity",
            last_activity.isoformat() if last_activity else None,
            recency * 10,
            "lead.last_activity_at",
        ),
        _evidence_point(
            "engagement",
            "channel_diversity",
            sorted(channels),
            channel_diversity * 10,
            "crm_engagements.channel",
        ),
    ]

    missing_data: list[dict[str, Any]] = []
    if not lead.email:
        missing_data.append({"field": "email", "reason": "missing", "severity": "high"})
    if not lead.phone:
        missing_data.append({"field": "phone", "reason": "missing", "severity": "high"})
    if not lead.company_name:
        missing_data.append({"field": "company_name", "reason": "missing", "severity": "medium"})
    if value_score <= 0:
        missing_data.append(
            {"field": "estimated_value", "reason": "missing_or_zero", "severity": "medium"}
        )
    if total_count == 0:
        missing_data.append({"field": "engagement", "reason": "no_engagements", "severity": "high"})
    if last_activity is None:
        missing_data.append(
            {"field": "recent_activity", "reason": "no_activity", "severity": "medium"}
        )
    elif recency == 0:
        missing_data.append(
            {"field": "recent_activity", "reason": "stale_activity", "severity": "low"}
        )

    present = sum(
        [
            bool(lead.email),
            bool(lead.phone),
            bool(lead.company_name),
            value_score > 0,
            total_count > 0,
            recency > 0,
        ]
    )
    completeness = present / len(CORE_SIGNAL_FIELDS)
    volume = min((total_count + len(channels)) / 20.0, 1.0)

    return {
        "features": features,
        "components": {
            "fit": {
                "points": round(fit_points, 2),
                "max": 40,
                "signals": [entry for entry in evidence if entry["component"] == "fit"],
            },
            "intent": {
                "points": round(intent_points, 2),
                "max": 35,
                "signals": [entry for entry in evidence if entry["component"] == "intent"],
            },
            "engagement": {
                "points": round(engagement_points, 2),
                "max": 25,
                "signals": [entry for entry in evidence if entry["component"] == "engagement"],
            },
            "score": round(total_score, 2),
        },
        "evidence": evidence,
        "missing_data": missing_data,
        "completeness": completeness,
        "volume": volume,
    }


def _baseline_score(lead: Lead) -> tuple[int, str, dict[str, Any]]:
    result = calculate_lead_score(lead, include_status=False)
    return int(result["score"]), str(result["grade"]), dict(result["features"])


async def _outcomes_for_leads(
    db: AsyncSession, tenant_id: UUID, lead_ids: list[UUID]
) -> dict[UUID, int]:
    outcomes: dict[UUID, int] = {}
    if not lead_ids:
        return outcomes
    leads = list(
        (await db.scalars(select(Lead).where(Lead.tenant_id == tenant_id, Lead.id.in_(lead_ids)))).all()
    )
    for lead in leads:
        status = (lead.status or "").lower()
        if status == "won":
            outcomes[lead.id] = 1
        elif status == "lost":
            outcomes[lead.id] = 0
    deals = list(
        (
            await db.scalars(
                select(Deal).where(Deal.tenant_id == tenant_id, Deal.lead_id.in_(lead_ids))
            )
        ).all()
    )
    deal_outcomes: dict[UUID, set[str]] = {}
    for deal in deals:
        if deal.lead_id:
            deal_outcomes.setdefault(deal.lead_id, set()).add((deal.stage or "").lower())
    for lead_id, stages in deal_outcomes.items():
        if "won" in stages:
            outcomes[lead_id] = 1
        elif "lost" in stages:
            outcomes.setdefault(lead_id, 0)
    return outcomes


async def _load_dataset(db: AsyncSession, user: User) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    leads = list(
        (
            await db.scalars(
                select(Lead).where(Lead.tenant_id == tenant_id, Lead.is_active.is_(True))
            )
        ).all()
    )
    lead_ids = [lead.id for lead in leads]
    engagement_map = await _engagement_map(db, tenant_id, lead_ids)
    outcomes = await _outcomes_for_leads(db, tenant_id, lead_ids)

    samples: list[dict[str, Any]] = []
    for lead in leads:
        label = outcomes.get(lead.id)
        if label is None:
            continue
        evidence = build_evidence(lead, engagement_map.get(lead.id))
        baseline_score, baseline_grade, baseline_features = _baseline_score(lead)
        samples.append(
            {
                "lead_id": str(lead.id),
                "label": int(label),
                "features": evidence["features"],
                "missing": [item["field"] for item in evidence["missing_data"]],
                "completeness": evidence["completeness"],
                "baseline_score": baseline_score,
                "baseline_grade": baseline_grade,
                "baseline_features": baseline_features,
                "source": evidence["features"]["source"],
            }
        )

    positives = sum(1 for sample in samples if sample["label"] == 1)
    negatives = len(samples) - positives
    total_leads = len(leads)
    unlabelled = total_leads - len(samples)
    missing_rates = {
        field: round(
            sum(1 for sample in samples if field in sample["missing"]) / max(len(samples), 1), 4
        )
        for field in CORE_SIGNAL_FIELDS
    }
    average_completeness = round(
        sum(sample["completeness"] for sample in samples) / max(len(samples), 1), 4
    )
    class_balance = round(min(positives, negatives) / max(positives, negatives, 1), 4)

    warnings: list[dict[str, Any]] = []
    reasons: list[str] = []
    if len(samples) < MIN_TRAIN_SAMPLES:
        reasons.append(f"labelled_samples_below_{MIN_TRAIN_SAMPLES}")
    if positives < MIN_CLASS_SAMPLES or negatives < MIN_CLASS_SAMPLES:
        reasons.append(f"class_samples_below_{MIN_CLASS_SAMPLES}")
    if average_completeness < MIN_FEATURE_COMPLETENESS:
        reasons.append("feature_completeness_below_threshold")
    identity_missing_max = max(
        missing_rates.get(field, 0.0)
        for field in ("email", "phone", "company_name", "estimated_value")
    )
    if identity_missing_max > MAX_MISSING_RATE:
        reasons.append("missing_rate_above_threshold")
    if reasons:
        warnings.append(
            {
                "code": "insufficient_training_data",
                "message": "Dataset does not meet the minimum sufficiency criteria.",
                "reasons": reasons,
            }
        )
    if class_balance < 0.4 and samples:
        warnings.append(
            {
                "code": "class_imbalance",
                "message": "Won and lost outcome classes are imbalanced.",
                "class_balance": class_balance,
            }
        )
    if max(missing_rates.values(), default=0.0) > 0.4:
        warnings.append(
            {
                "code": "high_missing_rate",
                "message": "One or more qualification features are frequently missing.",
                "missing_rates": missing_rates,
            }
        )
    if unlabelled > 0:
        warnings.append(
            {
                "code": "unlabelled_leads_excluded",
                "message": "Leads without a won or lost outcome were excluded.",
                "count": unlabelled,
            }
        )

    sufficient = not reasons
    data_quality = {
        "total_leads": total_leads,
        "labelled_samples": len(samples),
        "positive": positives,
        "negative": negatives,
        "unlabelled_excluded": unlabelled,
        "class_balance": class_balance,
        "feature_completeness": average_completeness,
        "missing_rates": missing_rates,
        "leakage_safe": True,
        "leakage_fields_excluded": sorted(LEAKAGE_FIELDS),
        "features_used": FEATURE_NAMES,
        "sufficient": sufficient,
        "minimums": {
            "labelled_samples": MIN_TRAIN_SAMPLES,
            "per_class_samples": MIN_CLASS_SAMPLES,
            "feature_completeness": MIN_FEATURE_COMPLETENESS,
            "max_missing_rate": MAX_MISSING_RATE,
        },
        "warnings": warnings,
    }
    return {"samples": samples, "data_quality": data_quality}


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def _dot(weights: list[float], vector: list[float]) -> float:
    return sum(weight * item for weight, item in zip(weights, vector, strict=True))


def _vector(sample_features: dict[str, Any]) -> list[float]:
    return [1.0] + [float(sample_features.get(name, 0.0) or 0.0) for name in FEATURE_NAMES]


def _split_samples(
    samples: list[dict[str, Any]], test_size: float, seed: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    for label in (0, 1):
        if sum(sample["label"] == label for sample in samples) < 2:
            raise ValidationError("Each outcome class needs at least two samples for a train/test split")
    ordered = sorted(
        samples,
        key=lambda sample: hashlib.sha256(
            f"{seed}:{sample['lead_id']}".encode()
        ).hexdigest(),
    )
    test_count = max(1, int(round(len(ordered) * test_size)))
    test_count = min(test_count, len(ordered) - 1)
    test = ordered[:test_count]
    test_ids = {sample["lead_id"] for sample in test}
    train = [sample for sample in ordered if sample["lead_id"] not in test_ids]
    for label in (0, 1):
        if not any(sample["label"] == label for sample in test):
            candidate = next(
                (sample for sample in train if sample["label"] == label),
                None,
            )
            if candidate is None:
                raise ValidationError(
                    "Each outcome class needs at least two samples for a train/test split"
                )
            train.remove(candidate)
            test.append(candidate)
    return train, test


def _train_logistic(train: list[dict[str, Any]]) -> list[float]:
    weights = [0.0] * (len(FEATURE_NAMES) + 1)
    positives = sum(1 for sample in train if sample["label"] == 1)
    negatives = len(train) - positives
    positive_weight = len(train) / (2.0 * max(positives, 1))
    negative_weight = len(train) / (2.0 * max(negatives, 1))
    for _ in range(600):
        gradients = [0.0] * (len(FEATURE_NAMES) + 1)
        for sample in train:
            vector = _vector(sample["features"])
            probability = _sigmoid(_dot(weights, vector))
            class_weight = positive_weight if sample["label"] == 1 else negative_weight
            error = (probability - float(sample["label"])) * class_weight
            for index, value in enumerate(vector):
                gradients[index] += error * value
        for index in range(len(weights)):
            gradients[index] /= len(train)
        for index in range(1, len(weights)):
            gradients[index] += 0.01 * weights[index]
        for index in range(len(weights)):
            weights[index] -= 0.2 * gradients[index]
    return weights


def _probability(weights: list[float], features: dict[str, Any]) -> float:
    return _sigmoid(_dot(weights, _vector(features)))


def _auc(probabilities: list[float], labels: list[int]) -> float:
    positives = [p for p, y in zip(probabilities, labels, strict=True) if y == 1]
    negatives = [p for p, y in zip(probabilities, labels, strict=True) if y == 0]
    if not positives or not negatives:
        return 0.0
    wins = 0.0
    for positive in positives:
        for negative in negatives:
            if positive > negative:
                wins += 1.0
            elif positive == negative:
                wins += 0.5
    return wins / (len(positives) * len(negatives))


def _metrics(probabilities: list[float], labels: list[int], threshold: float) -> dict[str, Any]:
    true_positive = false_positive = true_negative = false_negative = 0
    for probability, label in zip(probabilities, labels, strict=True):
        predicted = 1 if probability >= threshold else 0
        if predicted == 1 and label == 1:
            true_positive += 1
        elif predicted == 1 and label == 0:
            false_positive += 1
        elif predicted == 0 and label == 0:
            true_negative += 1
        else:
            false_negative += 1
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    total = len(labels)
    accuracy = (true_positive + true_negative) / total if total else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "accuracy": round(accuracy, 4),
        "auc": round(_auc(probabilities, labels), 4),
        "support": total,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "true_negative": true_negative,
        "false_negative": false_negative,
        "threshold": threshold,
    }


def _top_k(probabilities: list[float], labels: list[int], share: float = 0.2) -> dict[str, Any]:
    if not probabilities:
        return {"precision": 0.0, "capture": 0.0, "k": 0}
    ranked = sorted(
        zip(probabilities, labels, strict=True), key=lambda item: item[0], reverse=True
    )
    k = max(1, int(math.ceil(len(ranked) * share)))
    top = ranked[:k]
    positives = sum(1 for _, label in ranked if label == 1)
    captured = sum(1 for _, label in top if label == 1)
    return {
        "precision": round(captured / k, 4),
        "capture": round(captured / positives, 4) if positives else 0.0,
        "k": k,
    }


def _business_lift(
    model_probabilities: list[float],
    baseline_probabilities: list[float],
    labels: list[int],
) -> dict[str, Any]:
    model_top = _top_k(model_probabilities, labels)
    baseline_top = _top_k(baseline_probabilities, labels)
    return {
        "model_top_k": model_top,
        "baseline_top_k": baseline_top,
        "precision_lift": round(model_top["precision"] - baseline_top["precision"], 4),
        "capture_lift": round(model_top["capture"] - baseline_top["capture"], 4),
    }


def _fairness(
    samples: list[dict[str, Any]], probabilities: list[float], threshold: float
) -> dict[str, Any]:
    groups: dict[str, list[tuple[float, int]]] = {}
    for sample, probability in zip(samples, probabilities, strict=True):
        groups.setdefault(str(sample.get("source") or "unknown"), []).append(
            (probability, int(sample["label"]))
        )
    rows: dict[str, dict[str, Any]] = {}
    for group, rows_data in sorted(groups.items()):
        if len(rows_data) < 2:
            continue
        tp = sum(1 for p, y in rows_data if p >= threshold and y == 1)
        predicted = sum(1 for p, _ in rows_data if p >= threshold)
        positives = sum(1 for _, y in rows_data if y == 1)
        rows[group] = {
            "samples": len(rows_data),
            "positives": positives,
            "precision": round(tp / predicted, 4) if predicted else 0.0,
            "recall": round(tp / positives, 4) if positives else 0.0,
        }
    precisions = [row["precision"] for row in rows.values()]
    disparity = round(max(precisions) - min(precisions), 4) if len(precisions) > 1 else 0.0
    return {
        "group_by": "source",
        "groups": rows,
        "precision_disparity": disparity,
        "status": "insufficient_data" if not rows else ("review" if disparity > 0.25 else "ok"),
    }


def _comparison(
    model_metrics: dict[str, Any],
    baseline_metrics: dict[str, Any],
    business_lift: dict[str, Any],
) -> dict[str, Any]:
    f1_lift = round(model_metrics["f1"] - baseline_metrics["f1"], 4)
    precision_lift = round(model_metrics["precision"] - baseline_metrics["precision"], 4)
    recall_lift = round(model_metrics["recall"] - baseline_metrics["recall"], 4)
    auc_lift = round(model_metrics["auc"] - baseline_metrics["auc"], 4)
    improves = bool(
        f1_lift > 0
        or (auc_lift > 0 and precision_lift >= 0)
        or business_lift.get("precision_lift", 0) > 0
        or business_lift.get("capture_lift", 0) > 0
    )
    return {
        "f1_lift": f1_lift,
        "precision_lift": precision_lift,
        "recall_lift": recall_lift,
        "auc_lift": auc_lift,
        "business_precision_lift": business_lift.get("precision_lift", 0),
        "business_capture_lift": business_lift.get("capture_lift", 0),
        "improves": improves,
    }


def _dataset_baseline_metrics(samples: list[dict[str, Any]]) -> dict[str, Any]:
    probabilities = [sample["baseline_score"] / 100.0 for sample in samples]
    labels = [sample["label"] for sample in samples]
    return _metrics(probabilities, labels, 0.6)


async def get_dataset_report(db: AsyncSession, user: User) -> dict[str, Any]:
    dataset = await _load_dataset(db, user)
    samples = dataset["samples"]
    return {
        "model_version": BASELINE_MODEL_VERSION,
        "baseline_metrics": _dataset_baseline_metrics(samples),
        "data_quality": dataset["data_quality"],
        "generated_at": _now(),
    }


def _model_version() -> str:
    return f"qualification-v{_now().strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:6]}"


async def train_model(db: AsyncSession, user: User, request: Any) -> QualificationModel:
    tenant_id = require_tenant(user)
    dataset = await _load_dataset(db, user)
    data_quality = dataset["data_quality"]
    if not data_quality.get("sufficient"):
        raise ValidationError(
            "Insufficient labelled outcome data to train a predictive model",
            extra={"data_quality": data_quality},
        )
    samples = dataset["samples"]
    train, test = _split_samples(samples, float(request.test_size), int(request.seed))
    if not train:
        raise ValidationError("Training split is empty")

    weights = _train_logistic(train)
    model_probabilities = [_probability(weights, sample["features"]) for sample in test]
    baseline_probabilities = [sample["baseline_score"] / 100.0 for sample in test]
    labels = [sample["label"] for sample in test]
    model_metrics = _metrics(model_probabilities, labels, 0.5)
    baseline_metrics = _metrics(baseline_probabilities, labels, 0.6)
    business_lift = _business_lift(model_probabilities, baseline_probabilities, labels)
    comparison = _comparison(model_metrics, baseline_metrics, business_lift)
    fairness = _fairness(test, model_probabilities, 0.5)

    feature_means = {
        name: round(
            sum(float(sample["features"].get(name, 0.0) or 0.0) for sample in train)
            / max(len(train), 1),
            4,
        )
        for name in FEATURE_NAMES
    }
    now = _now()
    version = _model_version()
    artifact = {
        "model_type": MODEL_TYPE,
        "weights": [round(weight, 6) for weight in weights],
        "feature_names": FEATURE_NAMES,
        "threshold": 0.5,
        "feature_means": feature_means,
        "trained_at": now.isoformat(),
        "seed": int(request.seed),
    }
    training_summary = {
        "train_samples": len(train),
        "test_samples": len(test),
        "positive_train": sum(1 for sample in train if sample["label"] == 1),
        "negative_train": sum(1 for sample in train if sample["label"] == 0),
        "positive_test": sum(1 for sample in test if sample["label"] == 1),
        "negative_test": sum(1 for sample in test if sample["label"] == 0),
        "test_size": float(request.test_size),
        "seed": int(request.seed),
        "fairness": fairness,
        "business_lift": business_lift,
    }
    model = QualificationModel(
        tenant_id=tenant_id,
        created_by_id=user.id,
        name=request.name or f"Qualification model {now.date().isoformat()}",
        version=version,
        model_type=MODEL_TYPE,
        status="candidate",
        artifact=artifact,
        feature_names=FEATURE_NAMES,
        training_summary=training_summary,
        metrics=model_metrics,
        baseline_metrics=baseline_metrics,
        comparison=comparison,
        data_quality=data_quality,
        trained_at=now,
        notes=request.notes,
    )
    db.add(model)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="train",
        module="crm",
        entity="QualificationModel",
        entity_id=model.id,
        changes={
            "version": version,
            "metrics": model_metrics,
            "baseline_metrics": baseline_metrics,
            "comparison": comparison,
        },
    )
    await db.commit()
    await db.refresh(model)
    await publish(
        "qualification.model.trained",
        {
            "tenant_id": str(tenant_id),
            "model_id": str(model.id),
            "version": model.version,
            "status": model.status,
            "improves": comparison["improves"],
        },
    )
    return model


async def _get_model(db: AsyncSession, user: User, model_id: UUID) -> QualificationModel:
    tenant_id = require_tenant(user)
    model = await db.scalar(
        select(QualificationModel).where(
            QualificationModel.id == model_id,
            QualificationModel.tenant_id == tenant_id,
        )
    )
    if model is None:
        raise NotFoundError("QualificationModel not found")
    return model


async def list_models(db: AsyncSession, user: User, limit: int = 100) -> list[QualificationModel]:
    tenant_id = require_tenant(user)
    stmt = (
        select(QualificationModel)
        .where(QualificationModel.tenant_id == tenant_id)
        .order_by(QualificationModel.trained_at.desc())
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())


async def get_model(db: AsyncSession, user: User, model_id: UUID) -> QualificationModel:
    return await _get_model(db, user, model_id)


def _is_stale(model: QualificationModel, now: Optional[datetime] = None) -> bool:
    now = now or _now()
    trained_at = _aware(model.trained_at)
    if trained_at is None:
        return True
    if trained_at + timedelta(days=MODEL_STALE_DAYS) < now:
        return True
    return not bool((model.artifact or {}).get("weights"))


async def get_active_model(
    db: AsyncSession, user: User
) -> tuple[Optional[QualificationModel], bool]:
    tenant_id = require_tenant(user)
    models = list(
        (
            await db.scalars(
                select(QualificationModel)
                .where(
                    QualificationModel.tenant_id == tenant_id,
                    QualificationModel.status == "approved",
                    QualificationModel.is_active.is_(True),
                )
                .order_by(
                    QualificationModel.approved_at.desc(),
                    QualificationModel.trained_at.desc(),
                )
                .limit(5)
            )
        ).all()
    )
    if not models:
        return None, False
    model = models[0]
    return model, _is_stale(model)


async def approve_model(
    db: AsyncSession, user: User, model_id: UUID, request: Any
) -> QualificationModel:
    tenant_id = require_tenant(user)
    model = await _get_model(db, user, model_id)
    if model.status != "candidate":
        raise ConflictError("Only candidate models can be approved")
    if not bool((model.comparison or {}).get("improves")):
        raise ValidationError(
            "Candidate model does not improve over the rule-v1 baseline",
            extra={"comparison": model.comparison, "baseline_metrics": model.baseline_metrics},
        )
    now = _now()
    approved = list(
        (
            await db.scalars(
                select(QualificationModel).where(
                    QualificationModel.tenant_id == tenant_id,
                    QualificationModel.status == "approved",
                    QualificationModel.id != model.id,
                )
            )
        ).all()
    )
    for previous in approved:
        previous.status = "retired"
        previous.retired_at = now
    model.status = "approved"
    model.approved_by_id = user.id
    model.approved_at = now
    if request.notes:
        model.notes = request.notes
    await record_audit(
        db,
        user=user,
        action="approve",
        module="crm",
        entity="QualificationModel",
        entity_id=model.id,
        changes={"version": model.version, "comparison": model.comparison},
    )
    await db.commit()
    await db.refresh(model)
    await publish(
        "qualification.model.approved",
        {
            "tenant_id": str(tenant_id),
            "model_id": str(model.id),
            "version": model.version,
            "retired_model_ids": [str(item.id) for item in approved],
        },
    )
    return model


async def rollback_scoring(db: AsyncSession, user: User) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    now = _now()
    approved = list(
        (
            await db.scalars(
                select(QualificationModel).where(
                    QualificationModel.tenant_id == tenant_id,
                    QualificationModel.status == "approved",
                )
            )
        ).all()
    )
    retired_ids: list[UUID] = []
    for model in approved:
        model.status = "rolled_back"
        model.retired_at = now
        retired_ids.append(model.id)
    await record_audit(
        db,
        user=user,
        action="rollback",
        module="crm",
        entity="QualificationModel",
        entity_id=retired_ids[0] if retired_ids else None,
        changes={"retired_model_ids": [str(item) for item in retired_ids]},
    )
    await db.commit()
    if retired_ids:
        await publish(
            "qualification.model.rolled_back",
            {
                "tenant_id": str(tenant_id),
                "retired_model_ids": [str(item) for item in retired_ids],
                "active_model_version": BASELINE_MODEL_VERSION,
            },
        )
    return {
        "status": "rolled_back",
        "retired_model_ids": retired_ids,
        "active_model_version": BASELINE_MODEL_VERSION,
        "rolled_back_at": now,
    }


def _top_model_features(features: dict[str, Any], artifact: dict[str, Any]) -> list[dict[str, Any]]:
    weights = artifact.get("weights") or []
    rows: list[dict[str, Any]] = []
    for index, name in enumerate(FEATURE_NAMES):
        value = float(features.get(name, 0.0) or 0.0)
        weight = float(weights[index + 1]) if index + 1 < len(weights) else 0.0
        contribution = weight * value
        rows.append(
            {
                "name": name,
                "value": round(value, 4),
                "weight": round(weight, 4),
                "contribution": round(contribution, 4),
            }
        )
    rows.sort(key=lambda row: (-abs(row["contribution"]), row["name"]))
    return rows[:5]


def _confidence(
    *,
    model_used: bool,
    probability: Optional[float],
    score: int,
    completeness: float,
    volume: float,
) -> float:
    if model_used and probability is not None:
        margin = abs(probability - 0.5) * 2.0
        value = 0.35 * margin + 0.35 * completeness + 0.30 * volume
    else:
        margin = abs(score - 50) / 50.0
        value = 0.40 * completeness + 0.30 * volume + 0.30 * margin
    return round(max(0.0, min(1.0, value)), 4)


def _recommendation_payload(
    lead: Lead,
    evidence: dict[str, Any],
    *,
    score: int,
    confidence: float,
    requires_review: bool,
    fallback_reason: Optional[str],
) -> dict[str, Any]:
    missing = {item["field"]: item for item in evidence["missing_data"]}
    components = evidence["components"]
    overall = f"score {score}/100 (fit {components['fit']['points']}, intent {components['intent']['points']}, engagement {components['engagement']['points']})"
    if requires_review:
        reason = ", ".join(sorted(missing)) or "low confidence"
        return {
            "action": "Manual review of qualification evidence",
            "rationale": f"Prediction confidence is {confidence:.0%}; review missing or weak evidence ({reason}) before acting. Baseline {overall}.",
            "priority": "high",
            "due_in_days": 1,
        }
    if "email" in missing and "phone" in missing:
        return {
            "action": "Enrich contact details before outreach",
            "rationale": f"No email or phone is available, so outreach cannot be prioritised reliably ({overall}).",
            "priority": "high",
            "due_in_days": 1,
        }
    if "estimated_value" in missing:
        return {
            "action": "Qualify budget and buying timeline",
            "rationale": f"Estimated value is missing. Confirm budget, authority and timing to improve fit and intent evidence ({overall}).",
            "priority": "high",
            "due_in_days": 2,
        }
    if "company_name" in missing:
        return {
            "action": "Identify the account and decision maker",
            "rationale": f"Company context is missing. Confirm the buying entity and decision maker before qualification ({overall}).",
            "priority": "medium",
            "due_in_days": 2,
        }
    if "engagement" in missing:
        return {
            "action": "Start outreach on the preferred channel",
            "rationale": f"No engagement has been recorded yet. Initiate contact and capture fit and intent responses ({overall}).",
            "priority": "medium",
            "due_in_days": 2,
        }
    if "recent_activity" in missing:
        return {
            "action": "Re-engage with a personalised check-in",
            "rationale": f"Activity is stale or absent. Re-open the conversation and confirm the next step ({overall}).",
            "priority": "medium",
            "due_in_days": 3,
        }
    if score >= 75:
        return {
            "action": "Send proposal and confirm the next step",
            "rationale": f"Strong fit, intent and engagement evidence support advancing the opportunity ({overall}).",
            "priority": "high",
            "due_in_days": 2,
        }
    if score >= 50:
        return {
            "action": "Book a discovery call or product demo",
            "rationale": f"Qualification evidence is promising but decision criteria still need confirmation ({overall}).",
            "priority": "medium",
            "due_in_days": 3,
        }
    return {
        "action": "Nurture with relevant educational content",
        "rationale": f"Fit and intent signals are limited. Nurture until stronger buying signals appear ({overall}).",
        "priority": "low",
        "due_in_days": 7,
    }


async def predict_lead(db: AsyncSession, user: User, lead_id: UUID) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    lead = await db.scalar(
        select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id)
    )
    if lead is None:
        raise NotFoundError("Lead not found")

    engagement = (await _engagement_map(db, tenant_id, [lead.id])).get(lead.id)
    evidence = build_evidence(lead, engagement)
    baseline_score, baseline_grade, baseline_features = _baseline_score(lead)
    model, stale = await get_active_model(db, user)
    now = _now()

    fallback_reason: Optional[str] = None
    stale_model = False
    probability: Optional[float] = None
    if model is None:
        fallback_reason = "no_approved_model"
    elif stale:
        stale_model = True
        fallback_reason = "stale_model"
    elif not (model.artifact or {}).get("weights"):
        stale_model = True
        fallback_reason = "invalid_model_artifact"
        model = None

    if model is not None and probability is None and fallback_reason is None:
        probability = _probability(model.artifact.get("weights") or [], evidence["features"])
        score = int(round(probability * 100))
        grade = _grade(score)
        model_version = model.version
        top_features = _top_model_features(evidence["features"], model.artifact or {})
        model_id = model.id
        confidence = _confidence(
            model_used=True,
            probability=probability,
            score=score,
            completeness=evidence["completeness"],
            volume=evidence["volume"],
        )
    else:
        model = None
        score = baseline_score
        grade = baseline_grade
        model_version = BASELINE_MODEL_VERSION
        top_features = list(baseline_features.get("top_features") or [])
        model_id = None
        confidence = _confidence(
            model_used=False,
            probability=None,
            score=score,
            completeness=evidence["completeness"],
            volume=evidence["volume"],
        )

    requires_review = bool(confidence < MIN_CONFIDENCE or len(evidence["missing_data"]) >= 3)
    prediction = QualificationPrediction(
        tenant_id=tenant_id,
        created_by_id=user.id,
        lead_id=lead.id,
        model_id=model_id,
        model_version=model_version,
        score=score,
        grade=grade,
        confidence=Decimal(str(confidence)),
        components=evidence["components"],
        evidence=evidence["evidence"],
        top_features=top_features,
        missing_data=evidence["missing_data"],
        features=evidence["features"],
        baseline_score=baseline_score,
        baseline_grade=baseline_grade,
        requires_review=requires_review,
        stale_model=stale_model,
        fallback_reason=fallback_reason,
        predicted_at=now,
    )
    db.add(prediction)
    await db.flush()

    action = _recommendation_payload(
        lead,
        evidence,
        score=score,
        confidence=confidence,
        requires_review=requires_review,
        fallback_reason=fallback_reason,
    )
    recommendation = QualificationRecommendation(
        tenant_id=tenant_id,
        created_by_id=user.id,
        lead_id=lead.id,
        prediction_id=prediction.id,
        model_version=model_version,
        action=action["action"],
        rationale=action["rationale"],
        confidence=Decimal(str(confidence)),
        priority=action["priority"],
        due_in_days=int(action["due_in_days"]),
        status="proposed",
    )
    db.add(recommendation)
    await db.flush()
    await record_audit(
        db,
        user=user,
        action="predict",
        module="crm",
        entity="Lead",
        entity_id=lead.id,
        changes={
            "model_version": model_version,
            "score": score,
            "confidence": confidence,
            "requires_review": requires_review,
            "fallback_reason": fallback_reason,
            "recommendation": action["action"],
        },
    )
    await db.commit()
    await db.refresh(prediction)
    await db.refresh(recommendation)
    await publish(
        "qualification.predicted",
        {
            "tenant_id": str(tenant_id),
            "lead_id": str(lead.id),
            "prediction_id": str(prediction.id),
            "model_version": model_version,
            "score": score,
            "confidence": confidence,
            "requires_review": requires_review,
            "fallback_reason": fallback_reason,
            "recommendation_id": str(recommendation.id),
        },
    )
    return {"prediction": prediction, "recommendation": recommendation}


async def _get_lead(db: AsyncSession, user: User, lead_id: UUID) -> Lead:
    tenant_id = require_tenant(user)
    lead = await db.scalar(
        select(Lead).where(Lead.id == lead_id, Lead.tenant_id == tenant_id)
    )
    if lead is None:
        raise NotFoundError("Lead not found")
    return lead


async def latest_prediction(db: AsyncSession, user: User, lead_id: UUID) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    await _get_lead(db, user, lead_id)
    prediction = await db.scalar(
        select(QualificationPrediction)
        .where(
            QualificationPrediction.tenant_id == tenant_id,
            QualificationPrediction.lead_id == lead_id,
        )
        .order_by(QualificationPrediction.predicted_at.desc(), QualificationPrediction.created_at.desc())
        .limit(1)
    )
    if prediction is None:
        raise NotFoundError("Qualification prediction not found")
    recommendation = await db.scalar(
        select(QualificationRecommendation).where(
            QualificationRecommendation.tenant_id == tenant_id,
            QualificationRecommendation.prediction_id == prediction.id,
        )
    )
    if recommendation is None:
        raise NotFoundError("Qualification recommendation not found")
    return {"prediction": prediction, "recommendation": recommendation}


async def prediction_history(
    db: AsyncSession, user: User, lead_id: UUID, limit: int = 50
) -> list[QualificationPrediction]:
    tenant_id = require_tenant(user)
    await _get_lead(db, user, lead_id)
    stmt = (
        select(QualificationPrediction)
        .where(
            QualificationPrediction.tenant_id == tenant_id,
            QualificationPrediction.lead_id == lead_id,
        )
        .order_by(QualificationPrediction.predicted_at.desc(), QualificationPrediction.created_at.desc())
        .limit(limit)
    )
    return list((await db.scalars(stmt)).all())


async def list_recommendations(
    db: AsyncSession,
    user: User,
    *,
    lead_id: Optional[UUID] = None,
    status: Optional[str] = None,
    limit: int = 100,
) -> list[QualificationRecommendation]:
    tenant_id = require_tenant(user)
    stmt = select(QualificationRecommendation).where(
        QualificationRecommendation.tenant_id == tenant_id
    )
    if lead_id is not None:
        stmt = stmt.where(QualificationRecommendation.lead_id == lead_id)
    if status:
        stmt = stmt.where(QualificationRecommendation.status == status)
    stmt = stmt.order_by(
        QualificationRecommendation.created_at.desc()
    ).limit(limit)
    return list((await db.scalars(stmt)).all())


async def review_recommendation(
    db: AsyncSession, user: User, recommendation_id: UUID, request: Any
) -> QualificationRecommendation:
    tenant_id = require_tenant(user)
    recommendation = await db.scalar(
        select(QualificationRecommendation).where(
            QualificationRecommendation.id == recommendation_id,
            QualificationRecommendation.tenant_id == tenant_id,
        )
    )
    if recommendation is None:
        raise NotFoundError("QualificationRecommendation not found")
    if recommendation.status != "proposed":
        raise ConflictError("Recommendation has already been reviewed")
    decision = request.decision
    if decision in {"rejected", "overridden"} and not (request.override_reason or "").strip():
        raise ValidationError("An override reason is required when rejecting or overriding")
    if decision == "overridden" and not (request.override_action or "").strip():
        raise ValidationError("An override action is required when overriding a recommendation")
    now = _now()
    recommendation.status = decision
    if decision == "accepted":
        recommendation.override_action = None
        recommendation.override_reason = None
    else:
        recommendation.override_reason = request.override_reason.strip()
        recommendation.override_action = (
            request.override_action.strip() if request.override_action else None
        )
    recommendation.reviewed_by_id = user.id
    recommendation.reviewed_at = now
    await record_audit(
        db,
        user=user,
        action="review",
        module="crm",
        entity="QualificationRecommendation",
        entity_id=recommendation.id,
        changes={
            "decision": decision,
            "proposed_action": recommendation.action,
            "override_action": recommendation.override_action,
            "override_reason": recommendation.override_reason,
        },
    )
    await db.commit()
    await db.refresh(recommendation)
    await publish(
        "qualification.recommendation.reviewed",
        {
            "tenant_id": str(tenant_id),
            "recommendation_id": str(recommendation.id),
            "lead_id": str(recommendation.lead_id),
            "decision": decision,
            "override_action": recommendation.override_action,
        },
    )
    return recommendation


async def monitoring(
    db: AsyncSession, user: User, model_id: Optional[UUID] = None
) -> dict[str, Any]:
    tenant_id = require_tenant(user)
    now = _now()
    warnings: list[dict[str, Any]] = []
    model: Optional[QualificationModel] = None
    stale = False
    if model_id is not None:
        model = await _get_model(db, user, model_id)
        stale = _is_stale(model, now)
    else:
        model, stale = await get_active_model(db, user)

    if model is not None:
        stmt = select(QualificationPrediction).where(
            QualificationPrediction.tenant_id == tenant_id,
            QualificationPrediction.model_id == model.id,
        )
        model_version = model.version
        stale_model = stale
    else:
        stmt = select(QualificationPrediction).where(
            QualificationPrediction.tenant_id == tenant_id,
            QualificationPrediction.model_id.is_(None),
            QualificationPrediction.model_version == BASELINE_MODEL_VERSION,
        )
        model_version = BASELINE_MODEL_VERSION
        stale_model = False
        warnings.append(
            {
                "code": "fallback_to_rule_v1",
                "message": "No approved predictive model is active; deterministic rule-v1 fallback is in use.",
            }
        )
    if stale_model:
        warnings.append(
            {
                "code": "stale_model",
                "message": f"Approved model is older than {MODEL_STALE_DAYS} days or has no artifact.",
                "model_version": model_version,
            }
        )

    predictions = list(
        (await db.scalars(stmt.order_by(QualificationPrediction.predicted_at.asc()))).all()
    )
    lead_ids = list({prediction.lead_id for prediction in predictions})
    outcomes = await _outcomes_for_leads(db, tenant_id, lead_ids)
    evaluated = [prediction for prediction in predictions if prediction.lead_id in outcomes]
    labels = [outcomes[prediction.lead_id] for prediction in evaluated]
    model_probabilities = [prediction.score / 100.0 for prediction in evaluated]
    baseline_probabilities = [prediction.baseline_score / 100.0 for prediction in evaluated]
    metrics = _metrics(model_probabilities, labels, 0.6)
    baseline_metrics = _metrics(baseline_probabilities, labels, 0.6)
    business_lift = _business_lift(model_probabilities, baseline_probabilities, labels)
    comparison = _comparison(metrics, baseline_metrics, business_lift)

    drift: dict[str, Any] = {
        "status": "unavailable",
        "drift_score": None,
        "features": {},
    }
    if model is not None and evaluated:
        training_means = (model.artifact or {}).get("feature_means") or {}
        if training_means:
            feature_drift: dict[str, Any] = {}
            differences: list[float] = []
            for name in FEATURE_NAMES:
                if name not in training_means:
                    continue
                current_mean = sum(
                    float(prediction.features.get(name, 0.0) or 0.0) for prediction in evaluated
                ) / len(evaluated)
                difference = abs(current_mean - float(training_means[name]))
                differences.append(difference)
                feature_drift[name] = {
                    "training_mean": round(float(training_means[name]), 4),
                    "current_mean": round(current_mean, 4),
                    "absolute_difference": round(difference, 4),
                }
            drift_score = sum(differences) / len(differences) if differences else 0.0
            drift_status = "stable" if drift_score < 0.1 else ("watch" if drift_score < 0.25 else "drift")
            drift = {
                "status": drift_status,
                "drift_score": round(drift_score, 4),
                "features": feature_drift,
            }
            if drift_status == "drift":
                warnings.append(
                    {
                        "code": "feature_drift",
                        "message": "Feature distributions have drifted from training data.",
                        "drift_score": drift["drift_score"],
                    }
                )

    fairness: dict[str, Any] = {
        "group_by": "source",
        "groups": {},
        "precision_disparity": 0.0,
        "status": "insufficient_data",
    }
    if evaluated:
        groups: dict[str, list[tuple[float, int]]] = {}
        for prediction, label in zip(evaluated, labels, strict=True):
            source = str(prediction.features.get("source") or "unknown")
            groups.setdefault(source, []).append((prediction.score / 100.0, label))
        rows: dict[str, dict[str, Any]] = {}
        for group, rows_data in sorted(groups.items()):
            if len(rows_data) < 2:
                continue
            tp = sum(1 for p, y in rows_data if p >= 0.6 and y == 1)
            predicted = sum(1 for p, _ in rows_data if p >= 0.6)
            positives = sum(1 for _, y in rows_data if y == 1)
            rows[group] = {
                "samples": len(rows_data),
                "positives": positives,
                "precision": round(tp / predicted, 4) if predicted else 0.0,
                "recall": round(tp / positives, 4) if positives else 0.0,
            }
        precisions = [row["precision"] for row in rows.values()]
        disparity = round(max(precisions) - min(precisions), 4) if len(precisions) > 1 else 0.0
        fairness = {
            "group_by": "source",
            "groups": rows,
            "precision_disparity": disparity,
            "status": "insufficient_data" if not rows else ("review" if disparity > 0.25 else "ok"),
        }
        if disparity > 0.25:
            warnings.append(
                {
                    "code": "fairness_review",
                    "message": "Precision disparity across source groups exceeds threshold.",
                    "precision_disparity": disparity,
                }
            )

    if len(evaluated) < 10:
        warnings.append(
            {
                "code": "insufficient_evaluation_data",
                "message": "Fewer than 10 predictions have observed outcomes for monitoring.",
                "evaluated_count": len(evaluated),
            }
        )

    return {
        "model_id": model.id if model is not None else None,
        "model_version": model_version,
        "prediction_count": len(predictions),
        "evaluated_count": len(evaluated),
        "metrics": metrics,
        "baseline_metrics": baseline_metrics,
        "comparison": comparison,
        "drift": drift,
        "fairness": fairness,
        "business_lift": business_lift,
        "warnings": warnings,
        "evaluated_at": now,
    }
