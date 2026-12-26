"""Create the warehouse schema, generate synthetic data and bulk load it.

Usage:
    python -m app.data.seed                 # always rebuild the analytics tables
    python -m app.data.seed --if-empty      # only seed when the warehouse is empty
    python -m app.data.seed --seed 123      # alternative deterministic seed
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import psycopg
from sqlalchemy import text

from app.config import settings
from app.data.constants import SEED
from app.data.generator import generate_data
from app.db import Base, engine
from app.models import CopilotRun  # noqa: F401  (registers the app table)
from app.sqlguard.guard import ALLOWED_COLUMNS

TABLES: list[tuple[str, list[str]]] = [
    ("customers", ["customer_id", "full_name", "email", "segment", "region", "city", "signup_date", "is_active"]),
    ("products", ["product_id", "sku", "name", "category", "brand", "unit_price", "unit_cost", "launch_date", "is_active"]),
    ("orders", ["order_id", "customer_id", "session_id", "order_date", "status", "channel", "device", "region", "segment", "shipping_cost", "cancel_reason"]),
    ("order_items", ["order_item_id", "order_id", "product_id", "quantity", "unit_price", "unit_cost", "discount", "line_total"]),
    ("payments", ["payment_id", "order_id", "paid_at", "amount", "method", "status", "failure_reason"]),
    ("refunds", ["refund_id", "order_id", "order_item_id", "payment_id", "requested_at", "refunded_at", "amount", "reason", "status"]),
    ("website_events", ["event_id", "session_id", "customer_id", "occurred_at", "event_type", "product_id", "device", "source", "revenue"]),
    ("support_tickets", ["ticket_id", "customer_id", "order_id", "created_at", "category", "priority", "status", "first_response_minutes", "satisfaction_score"]),
]
READONLY_TABLES = [t for t, _ in TABLES]
# `customers` holds PII (full_name, email). The role gets column-level SELECT on the
# non-PII columns only, so PostgreSQL itself refuses whole-row reads (`SELECT c FROM customers c`)
# and the PII columns even if the AST guard were bypassed.
READONLY_COLUMN_GRANTS: dict[str, tuple[str, ...]] = {
    "customers": tuple(sorted(ALLOWED_COLUMNS["customers"])),
}
READONLY_TABLE_GRANTS = [t for t in READONLY_TABLES if t not in READONLY_COLUMN_GRANTS]


def apply_readonly_grants(conn: psycopg.Connection) -> bool:
    """Grant ``nexus_readonly`` the minimum: SELECT on the 7 plain warehouse tables and
    column-level SELECT on ``customers`` (never full_name / email).

    Idempotent. Also removes the blanket grants older versions left behind — SELECT on every
    table (including ``copilot_runs`` with the question history) and default privileges that
    auto-granted SELECT on tables created later.
    """
    with conn.cursor() as cur:
        has_role = cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'nexus_readonly'").fetchone()
        if not has_role:
            return False
        cur.execute("GRANT USAGE ON SCHEMA public TO nexus_readonly")
        cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        cur.execute(
            "ALTER DEFAULT PRIVILEGES FOR ROLE CURRENT_USER IN SCHEMA public "
            "REVOKE SELECT ON TABLES FROM nexus_readonly"
        )
        cur.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM nexus_readonly")
        cur.execute("GRANT SELECT ON " + ", ".join(READONLY_TABLE_GRANTS) + " TO nexus_readonly")
        for table, columns in READONLY_COLUMN_GRANTS.items():
            cur.execute(f"GRANT SELECT ({', '.join(columns)}) ON {table} TO nexus_readonly")
    return True


def _owner_dsn() -> str:
    return settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def warehouse_is_empty(conn: psycopg.Connection) -> bool:
    row = conn.execute("SELECT to_regclass('public.orders')").fetchone()
    if not row or row[0] is None:
        return True
    count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    return count == 0


def seed_database(seed: int = SEED, grant_readonly: bool = True) -> dict[str, int]:
    schema_sql = (Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8")
    t0 = time.perf_counter()
    print(f"[seed] generating synthetic data (seed={seed}) ...", flush=True)
    data = generate_data(seed)
    print(f"[seed] generated in {time.perf_counter() - t0:.1f}s: {data.counts()}", flush=True)

    t1 = time.perf_counter()
    with psycopg.connect(_owner_dsn(), autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            counts = data.counts()
            for table, columns in TABLES:
                rows = getattr(data, table)
                col_sql = ", ".join(columns)
                with cur.copy(f"COPY {table} ({col_sql}) FROM STDIN") as copy:
                    for row in rows:
                        copy.write_row(row)
            cur.execute("ANALYZE customers; ANALYZE products; ANALYZE orders; ANALYZE order_items;"
                        "ANALYZE payments; ANALYZE refunds; ANALYZE website_events; ANALYZE support_tickets;")
        conn.commit()
    Base.metadata.create_all(bind=engine)
    if grant_readonly:
        with psycopg.connect(_owner_dsn(), autocommit=True) as conn:
            if not apply_readonly_grants(conn):
                print("[seed] WARNING: role nexus_readonly does not exist; skipped GRANT", flush=True)
    print(f"[seed] loaded in {time.perf_counter() - t1:.1f}s: {counts}", flush=True)
    return counts


def print_headline(seed: int = SEED) -> None:
    """Print the planted June-vs-May story so the seed result is visible immediately."""
    sql = text(
        """
        WITH months(month_start) AS (
            VALUES (DATE '2026-05-01'), (DATE '2026-06-01')
        ),
        g AS (
            SELECT date_trunc('month', o.order_date)::date AS m,
                   SUM(oi.line_total) AS gross, SUM(oi.line_total - oi.quantity * oi.unit_cost) AS gross_margin,
                   COUNT(DISTINCT o.order_id) AS orders
            FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
            WHERE o.status = 'completed' AND o.order_date >= DATE '2026-05-01' AND o.order_date < DATE '2026-07-01'
            GROUP BY 1
        ),
        r AS (
            SELECT date_trunc('month', r.refunded_at)::date AS m, SUM(r.amount) AS refunds
            FROM refunds r
            WHERE r.status = 'approved' AND r.refunded_at >= DATE '2026-05-01' AND r.refunded_at < DATE '2026-07-01'
            GROUP BY 1
        )
        SELECT g.m, ROUND(g.gross, 2) AS gross, ROUND(COALESCE(r.refunds, 0), 2) AS refunds,
               ROUND(g.gross - COALESCE(r.refunds, 0), 2) AS net_revenue, g.orders
        FROM g LEFT JOIN r ON r.m = g.m ORDER BY g.m
        """
    )
    with engine.connect() as conn:
        rows = conn.execute(sql).mappings().all()
    print("[seed] headline months:")
    for row in rows:
        print(f"   {row['m']}  net_revenue=${row['net_revenue']:,.2f}  gross=${row['gross']:,.2f}  "
              f"refunds=${row['refunds']:,.2f}  completed_orders={row['orders']}")
    if len(rows) == 2:
        a, b = rows
        if a["net_revenue"]:
            print(f"   June vs May net revenue change: {(b['net_revenue'] / a['net_revenue'] - 1) * 100:+.1f}%")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the NexusIQ warehouse")
    parser.add_argument("--if-empty", action="store_true", help="skip if orders already exist")
    parser.add_argument("--grants-only", action="store_true", help="only (re)apply the readonly role grants")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args(argv)

    if args.grants_only:
        Base.metadata.create_all(bind=engine)
        with psycopg.connect(_owner_dsn(), autocommit=True) as conn:
            ok = apply_readonly_grants(conn)
        if not ok:
            print("[seed] WARNING: role nexus_readonly does not exist; skipped GRANT", flush=True)
            return 1
        print("[seed] readonly grants applied", flush=True)
        return 0

    if args.if_empty:
        with psycopg.connect(_owner_dsn()) as conn:
            if not warehouse_is_empty(conn):
                print("[seed] warehouse already populated; skipping (--if-empty)", flush=True)
                Base.metadata.create_all(bind=engine)
                return 0
    seed_database(seed=args.seed)
    print_headline()
    return 0


if __name__ == "__main__":
    sys.exit(main())
