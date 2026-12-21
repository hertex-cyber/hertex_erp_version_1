from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.modules.crm.qualification_models import QualificationModel

BASE = "/api/v1/crm"


async def _register_tenant(client) -> dict[str, str]:
    marker = uuid4().hex
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"qualification-{marker}@example.com",
            "password": "Quartz!Maple#R8v",
            "full_name": "Qualification Owner",
            "tenant_name": f"Qualification Tenant {marker}",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _seed_training_leads(client, auth, count: int = 10) -> dict[str, list[str]]:
    won_ids: list[str] = []
    lost_ids: list[str] = []
    marker = uuid4().hex[:8]
    for index in range(count):
        won = await client.post(
            f"{BASE}/leads",
            headers=auth,
            json={
                "name": f"Won qualification {marker} {index}",
                "email": f"won-{marker}-{index}@example.com",
                "source": "manual",
                "status": "won",
                "estimated_value": "0",
            },
        )
        assert won.status_code == 201, won.text
        won_ids.append(won.json()["id"])

        lost = await client.post(
            f"{BASE}/leads",
            headers=auth,
            json={
                "name": f"Lost qualification {marker} {index}",
                "email": f"lost-{marker}-{index}@example.com",
                "phone": f"9198{marker[:4]}{index:04d}",
                "company_name": f"Lost Co {marker} {index}",
                "source": "meta_lead_ads",
                "status": "lost",
                "estimated_value": "250000",
                "whatsapp_opt_in": True,
            },
        )
        assert lost.status_code == 201, lost.text
        lost_ids.append(lost.json()["id"])
    return {"won": won_ids, "lost": lost_ids}


async def _train_and_approve(client, auth) -> dict:
    trained = await client.post(
        f"{BASE}/qualification/models/train",
        headers=auth,
        json={"name": "Phase 9 candidate", "test_size": 0.25, "seed": 7},
    )
    assert trained.status_code == 201, trained.text
    model = trained.json()
    approved = await client.post(
        f"{BASE}/qualification/models/{model['id']}/approve",
        headers=auth,
        json={"notes": "Approved for pilot"},
    )
    assert approved.status_code == 200, approved.text
    return approved.json()


@pytest.mark.asyncio
async def test_qualification_training_prediction_review_and_monitoring(client):
    auth = await _register_tenant(client)
    leads = await _seed_training_leads(client, auth)

    dataset = await client.get(f"{BASE}/qualification/dataset", headers=auth)
    assert dataset.status_code == 200, dataset.text
    report = dataset.json()
    assert report["model_version"] == "rule-v1"
    assert report["data_quality"]["sufficient"] is True
    assert report["data_quality"]["leakage_safe"] is True
    assert "status" in report["data_quality"]["leakage_fields_excluded"]
    assert report["baseline_metrics"]["support"] == 20

    trained = await client.post(
        f"{BASE}/qualification/models/train",
        headers=auth,
        json={"name": "Phase 9 candidate", "test_size": 0.25, "seed": 7},
    )
    assert trained.status_code == 201, trained.text
    model = trained.json()
    assert model["status"] == "candidate"
    assert model["comparison"]["improves"] is True
    assert model["baseline_metrics"]["support"] == 5
    assert "status" not in model["feature_names"]

    approved = await client.post(
        f"{BASE}/qualification/models/{model['id']}/approve",
        headers=auth,
        json={"notes": "Approved for pilot"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_by_id"] is not None

    predicted = await client.post(
        f"{BASE}/qualification/leads/{leads['won'][0]}/predict", headers=auth
    )
    assert predicted.status_code == 201, predicted.text
    body = predicted.json()
    prediction = body["prediction"]
    recommendation = body["recommendation"]
    assert prediction["model_version"] == model["version"]
    assert prediction["model_id"] == model["id"]
    assert prediction["score"] > prediction["baseline_score"]
    assert set(prediction["components"]) >= {"fit", "intent", "engagement"}
    assert prediction["evidence"]
    assert prediction["top_features"]
    assert 0.0 <= prediction["confidence"] <= 1.0
    assert recommendation["status"] == "proposed"

    accepted = await client.post(
        f"{BASE}/qualification/recommendations/{recommendation['id']}/review",
        headers=auth,
        json={"decision": "accepted"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"

    second = await client.post(
        f"{BASE}/qualification/leads/{leads['lost'][0]}/predict", headers=auth
    )
    assert second.status_code == 201, second.text
    second_recommendation = second.json()["recommendation"]
    rejected_without_reason = await client.post(
        f"{BASE}/qualification/recommendations/{second_recommendation['id']}/review",
        headers=auth,
        json={"decision": "rejected"},
    )
    assert rejected_without_reason.status_code == 422
    overridden = await client.post(
        f"{BASE}/qualification/recommendations/{second_recommendation['id']}/review",
        headers=auth,
        json={
            "decision": "overridden",
            "override_action": "Call the account directly",
            "override_reason": "Rep has a warm introduction",
        },
    )
    assert overridden.status_code == 200, overridden.text
    assert overridden.json()["status"] == "overridden"
    assert overridden.json()["override_action"] == "Call the account directly"
    assert overridden.json()["override_reason"] == "Rep has a warm introduction"

    repeat_review = await client.post(
        f"{BASE}/qualification/recommendations/{second_recommendation['id']}/review",
        headers=auth,
        json={"decision": "accepted"},
    )
    assert repeat_review.status_code == 409

    sparse = await client.post(
        f"{BASE}/leads",
        headers=auth,
        json={"name": f"Sparse lead {uuid4().hex[:8]}", "source": "manual"},
    )
    assert sparse.status_code == 201, sparse.text
    sparse_prediction = await client.post(
        f"{BASE}/qualification/leads/{sparse.json()['id']}/predict", headers=auth
    )
    assert sparse_prediction.status_code == 201, sparse_prediction.text
    sparse_body = sparse_prediction.json()
    assert sparse_body["prediction"]["requires_review"] is True
    assert sparse_body["recommendation"]["action"] == "Manual review of qualification evidence"

    latest = await client.get(
        f"{BASE}/qualification/leads/{leads['won'][0]}", headers=auth
    )
    assert latest.status_code == 200, latest.text
    assert latest.json()["prediction"]["id"] == prediction["id"]

    monitoring = await client.get(
        f"{BASE}/qualification/monitoring",
        headers=auth,
        params={"model_id": model["id"]},
    )
    assert monitoring.status_code == 200, monitoring.text
    monitoring_body = monitoring.json()
    assert monitoring_body["model_version"] == model["version"]
    assert monitoring_body["evaluated_count"] >= 2
    assert "precision" in monitoring_body["metrics"]
    assert monitoring_body["drift"]["status"] in {"stable", "watch", "drift"}
    assert monitoring_body["fairness"]["group_by"] == "source"


@pytest.mark.asyncio
async def test_qualification_model_version_change_stale_fallback_and_rollback(client):
    auth = await _register_tenant(client)
    leads = await _seed_training_leads(client, auth)
    first = await _train_and_approve(client, auth)
    lead_id = leads["won"][0]

    first_prediction = await client.post(
        f"{BASE}/qualification/leads/{lead_id}/predict", headers=auth
    )
    assert first_prediction.status_code == 201, first_prediction.text
    assert first_prediction.json()["prediction"]["model_version"] == first["version"]

    trained_second = await client.post(
        f"{BASE}/qualification/models/train",
        headers=auth,
        json={"name": "Phase 9 second candidate", "test_size": 0.25, "seed": 11},
    )
    assert trained_second.status_code == 201, trained_second.text
    second = trained_second.json()
    approved_second = await client.post(
        f"{BASE}/qualification/models/{second['id']}/approve",
        headers=auth,
        json={"notes": "Second model"},
    )
    assert approved_second.status_code == 200, approved_second.text
    assert approved_second.json()["status"] == "approved"

    retired_first = await client.get(
        f"{BASE}/qualification/models/{first['id']}", headers=auth
    )
    assert retired_first.status_code == 200, retired_first.text
    assert retired_first.json()["status"] == "retired"

    second_prediction = await client.post(
        f"{BASE}/qualification/leads/{lead_id}/predict", headers=auth
    )
    assert second_prediction.status_code == 201, second_prediction.text
    assert second_prediction.json()["prediction"]["model_version"] == second["version"]

    history = await client.get(
        f"{BASE}/qualification/leads/{lead_id}/history", headers=auth
    )
    assert history.status_code == 200, history.text
    versions = [row["model_version"] for row in history.json()]
    assert first["version"] in versions
    assert second["version"] in versions

    async with AsyncSessionLocal() as db:
        model_row = await db.scalar(
            select(QualificationModel).where(QualificationModel.id == UUID(second["id"]))
        )
        assert model_row is not None
        model_row.trained_at = datetime.now(timezone.utc) - timedelta(days=120)
        await db.commit()

    stale_prediction = await client.post(
        f"{BASE}/qualification/leads/{lead_id}/predict", headers=auth
    )
    assert stale_prediction.status_code == 201, stale_prediction.text
    stale_body = stale_prediction.json()["prediction"]
    assert stale_body["stale_model"] is True
    assert stale_body["fallback_reason"] == "stale_model"
    assert stale_body["model_version"] == "rule-v1"
    assert stale_body["model_id"] is None

    async with AsyncSessionLocal() as db:
        model_row = await db.scalar(
            select(QualificationModel).where(QualificationModel.id == UUID(second["id"]))
        )
        assert model_row is not None
        model_row.trained_at = datetime.now(timezone.utc)
        await db.commit()

    rolled_back = await client.post(f"{BASE}/qualification/rollback", headers=auth)
    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["active_model_version"] == "rule-v1"
    assert second["id"] in rolled_back.json()["retired_model_ids"]

    fallback = await client.post(
        f"{BASE}/qualification/leads/{lead_id}/predict", headers=auth
    )
    assert fallback.status_code == 201, fallback.text
    fallback_body = fallback.json()["prediction"]
    assert fallback_body["model_version"] == "rule-v1"
    assert fallback_body["fallback_reason"] == "no_approved_model"
    assert fallback_body["model_id"] is None


@pytest.mark.asyncio
async def test_qualification_tenant_boundary_and_insufficient_data_gate(client):
    owner_auth = await _register_tenant(client)
    other_auth = await _register_tenant(client)
    leads = await _seed_training_leads(client, owner_auth)
    model = await _train_and_approve(client, owner_auth)

    foreign_model = await client.get(
        f"{BASE}/qualification/models/{model['id']}", headers=other_auth
    )
    assert foreign_model.status_code == 404
    foreign_predict = await client.post(
        f"{BASE}/qualification/leads/{leads['won'][0]}/predict", headers=other_auth
    )
    assert foreign_predict.status_code == 404

    insufficient = await client.post(
        f"{BASE}/qualification/models/train",
        headers=other_auth,
        json={"name": "No data"},
    )
    assert insufficient.status_code == 422
    assert insufficient.json()["errors"]["data_quality"]["sufficient"] is False
