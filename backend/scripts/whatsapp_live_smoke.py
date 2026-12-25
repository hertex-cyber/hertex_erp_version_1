#!/usr/bin/env python3
"""Opt-in Meta WhatsApp Cloud API smoke checks. Never prints access tokens."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.modules.integrations.adapters import WhatsAppCloudAdapter


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(f"missing required environment variable: {name}")
    return value


async def run(args) -> int:
    token = _required("WHATSAPP_SMOKE_ACCESS_TOKEN")
    phone_number_id = _required("WHATSAPP_SMOKE_PHONE_NUMBER_ID")
    waba_id = _required("WHATSAPP_SMOKE_WABA_ID")
    adapter = WhatsAppCloudAdapter(
        token=token,
        phone_number_id=phone_number_id,
        api_base=args.api_base or os.getenv("WHATSAPP_API_BASE") or "https://graph.facebook.com",
        api_version=args.api_version or os.getenv("WHATSAPP_API_VERSION") or "v23.0",
        simulated=False,
    )
    report = {"ok": True, "phone_number_id": phone_number_id, "checks": {}}

    phone = await adapter.graph_request(
        "GET",
        phone_number_id,
        params={"fields": "display_phone_number,verified_name,quality_rating,messaging_limit_tier,account_mode,platform_type"},
    )
    report["checks"]["account"] = {
        key: phone.get(key)
        for key in ("display_phone_number", "verified_name", "quality_rating", "messaging_limit_tier", "account_mode", "platform_type")
    }

    templates = await adapter.graph_request(
        "GET",
        f"{waba_id}/message_templates",
        params={"fields": "name,language,status,category", "limit": 20},
    )
    items = templates.get("data") or []
    report["checks"]["templates"] = {
        "count": len(items),
        "approved": sum(1 for item in items if str(item.get("status", "")).upper() == "APPROVED"),
        "names": [item.get("name") for item in items[:10]],
    }

    if args.send_template:
        if not args.confirm_send:
            raise SystemExit("--send-template requires --confirm-send and a consented test recipient via --to")
        to = _required("WHATSAPP_SMOKE_TO") if not args.to else args.to
        components = []
        if args.variable:
            components = [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": value} for value in args.variable],
                }
            ]
        result = await adapter.send_template(
            to=to,
            name=args.send_template,
            language=args.language,
            components=components or None,
        )
        report["checks"]["send"] = {
            "status": result.status,
            "external_id": result.external_id,
            "error_code": result.error_code,
            "retryable": result.retryable,
            "detail": result.detail,
        }
        if result.status != "sent":
            report["ok"] = False
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0 if report["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base")
    parser.add_argument("--api-version")
    parser.add_argument("--send-template", help="Approved Meta template name to send")
    parser.add_argument("--language", default="en_US")
    parser.add_argument("--to", help="Consented E.164 test recipient; falls back to WHATSAPP_SMOKE_TO")
    parser.add_argument("--variable", action="append", default=[], help="Body template variable in positional order; repeatable")
    parser.add_argument("--confirm-send", action="store_true", help="Explicitly allow one real message send")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
