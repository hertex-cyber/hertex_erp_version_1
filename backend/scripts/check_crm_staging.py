"""Run a repeatable live CRM staging acceptance smoke against a running API."""

import argparse
import json
import urllib.error
import urllib.request
import uuid


def request(base_url: str, method: str, path: str, token: str | None = None, body: dict | None = None):
    raw = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        data=raw,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode())


def require(status: int, expected: int, name: str, body: dict) -> None:
    if status != expected:
        raise RuntimeError(f"{name} failed: HTTP {status}: {body}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="admin@hertex.dev")
    parser.add_argument("--password", default="Admin@12345")
    args = parser.parse_args()

    status, health = request(args.base_url, "GET", "/health")
    require(status, 200, "health", health)

    status, login = request(
        args.base_url,
        "POST",
        "/api/v1/auth/login",
        body={"email": args.email, "password": args.password},
    )
    require(status, 200, "login", login)
    token = login["access_token"]

    marker = uuid.uuid4().hex
    status, lead = request(
        args.base_url,
        "POST",
        "/api/v1/crm/intake/leads",
        token,
        {
            "version": "1.0",
            "provider": "website",
            "source": "website",
            "utm_campaign": f"uat-{marker}",
            "name": f"UAT lead {marker}",
            "email": f"uat-{marker}@example.com",
            "phone": f"9198{marker[:8]}",
        },
    )
    require(status, 201, "website lead intake", lead)
    lead_id = lead["lead"]["id"]

    status, history = request(
        args.base_url,
        "GET",
        f"/api/v1/crm/leads/{lead_id}/assignment-history",
        token,
    )
    require(status, 200, "assignment history", history)

    status, ticket = request(
        args.base_url,
        "POST",
        "/api/v1/support/tickets",
        token,
        {
            "subject": f"UAT ticket {marker}",
            "description": "Automated staging acceptance ticket",
            "linked_lead_id": lead_id,
            "channel": "web",
            "priority": "medium",
        },
    )
    require(status, 201, "support ticket", ticket)

    status, operations = request(
        args.base_url,
        "GET",
        "/api/v1/crm/operations/health",
        token,
    )
    require(status, 200, "CRM operations health", operations)

    status, providers = request(
        args.base_url,
        "GET",
        "/api/v1/integrations/external/providers",
        token,
    )
    require(status, 200, "provider credential readiness", providers)

    print(
        json.dumps(
            {
                "status": "passed",
                "lead_id": lead_id,
                "ticket_id": ticket["id"],
                "assignment_history_rows": len(history),
                "operations": operations,
                "provider_readiness": [
                    {
                        "provider": item["provider"],
                        "configured": item["is_configured"],
                        "adapter_mode": item["adapter_mode"],
                        "missing_fields": item["missing_fields"],
                    }
                    for item in providers
                ],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
