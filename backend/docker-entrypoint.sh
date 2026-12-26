#!/bin/sh
# Container entrypoint: wait for PostgreSQL, seed the synthetic warehouse once
# (skipped when the tables already contain data), then exec the given command.
set -eu

wait_for_db() {
  python - <<'PY'
import os
import sys
import time

import psycopg

dsn = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1)
deadline = time.time() + 60
while True:
    try:
        with psycopg.connect(dsn, connect_timeout=3):
            sys.exit(0)
    except Exception as exc:  # noqa: BLE001 - keep retrying until the deadline
        if time.time() > deadline:
            print(f"[entrypoint] database is not reachable: {exc}", file=sys.stderr, flush=True)
            sys.exit(1)
        time.sleep(1)
PY
}

wait_for_db
python -m app.data.seed --if-empty
# Re-apply the read-only role's grants on every start (idempotent): needed when the volume
# already has data and the seed step is skipped, and it tightens grants on older volumes.
python -m app.data.seed --grants-only

exec "$@"
