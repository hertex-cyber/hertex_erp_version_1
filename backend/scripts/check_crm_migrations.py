"""CRM migration rehearsal for a fresh database and downgrade/recovery cycle."""

import argparse
import os
import subprocess
import sys


def _run(command: list[str], env: dict[str, str]) -> None:
    result = subprocess.run(command, env=env, text=True, capture_output=True)
    if result.returncode:
        raise SystemExit(
            f"{' '.join(command)} failed:\n{result.stdout}\n{result.stderr}"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--postgres-replay", action="store_true")
    args = parser.parse_args()
    if not args.postgres_replay:
        print("CRM migration rehearsal requires --postgres-replay and a fresh PostgreSQL database.")
        return
    env = os.environ.copy()
    database_url = env.get("DATABASE_URL", "")
    if database_url.startswith("sqlite"):
        print("CRM migration rehearsal skipped locally for SQLite; PostgreSQL replay is the CI release gate.")
        return
    env["AUTO_CREATE_TABLES"] = "false"
    env["AUTO_SEED"] = "false"
    env["SEED_DEMO_DATA"] = "false"
    _run([sys.executable, "-m", "alembic", "upgrade", "head"], env)
    _run([sys.executable, "-m", "alembic", "current"], env)
    _run([sys.executable, "-m", "alembic", "downgrade", "a9b0c1d2e3f4"], env)
    _run([sys.executable, "-m", "alembic", "upgrade", "head"], env)
    print("CRM migration rehearsal passed: fresh upgrade, qualification downgrade boundary, recovery upgrade.")


if __name__ == "__main__":
    main()
