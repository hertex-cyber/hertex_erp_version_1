"""Synchronise the permission catalog and built-in role templates in production."""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.seed import sync_rbac  # noqa: E402


async def main() -> None:
    summary = await sync_rbac()
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
