"""Small CRM intake/assignment burst smoke test."""

import argparse
import concurrent.futures
import json
import urllib.error
import urllib.request
import uuid


def _request(url: str, payload: dict, token: str | None = None) -> tuple[int, str]:
    raw = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=raw, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--token", required=True)
    parser.add_argument("--count", type=int, default=20)
    args = parser.parse_args()

    marker = uuid.uuid4().hex

    def submit(index: int) -> tuple[int, str]:
        payload = {
            "name": f"CRM load lead {marker}-{index}",
            "email": f"load-{marker}-{index}@example.com",
            "source": "manual",
            "estimated_value": "1000",
        }
        return _request(f"{args.base_url}/api/v1/crm/leads", payload, args.token)

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, args.count)) as pool:
        results = list(pool.map(submit, range(args.count)))
    failures = [(status, body) for status, body in results if status >= 400]
    if failures:
        raise SystemExit(f"CRM intake burst failures: {failures[:5]}")
    print(f"CRM intake burst passed: {args.count} concurrent submissions.")


if __name__ == "__main__":
    main()
