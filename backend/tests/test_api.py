"""API tests: health, meta, overview KPIs, Copilot (JSON + SSE streaming), trace endpoints."""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.db import SessionLocal
from app.main import app
from app.models import CopilotRun

CONV = "pytest-api"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
    with SessionLocal() as db:
        db.execute(delete(CopilotRun).where(CopilotRun.conversation_id.like("pytest-%")))
        db.commit()


def _parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in text.split("\n\n"):
        ev: str | None = None
        data: Any = None
        for line in block.splitlines():
            if line.startswith(":") and ev is None:
                continue
            if line.startswith("event: "):
                ev = line[len("event: "):].strip()
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if ev is not None:
            events.append((ev, data))
    return events


def _stream(client: TestClient, question: str, conversation_id: str = CONV) -> tuple[Any, list[tuple[str, dict[str, Any]]]]:
    with client.stream(
        "POST", "/api/copilot/ask/stream",
        json={"question": question, "conversation_id": conversation_id},
    ) as resp:
        body = "".join(resp.iter_text())
        return resp, _parse_sse(body)


# --------------------------------------------------------------------------- system
def test_health(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["database"] is True
    assert d["llm_enabled"] is False and d["mode"] == "offline"


def test_meta(client: TestClient) -> None:
    r = client.get("/api/meta")
    assert r.status_code == 200
    d = r.json()
    assert d["app"] == "NexusIQ"
    assert d["data_window"] == {"start": "2024-07-01", "end": "2026-06-30"}
    assert d["latest_month"] == "June 2026" and d["previous_month"] == "May 2026"
    assert len(d["categories"]) == 6 and "Laptops" in d["categories"]
    assert len(d["regions"]) == 5 and len(d["segments"]) == 3 and len(d["devices"]) == 3
    defs = d["metric_definitions"]
    for key in ("net_revenue", "gross_revenue", "gross_profit", "refund_rate", "aov", "conversion_rate", "cancellation_rate"):
        assert key in defs
    assert "approved refunds" in defs["net_revenue"].lower()
    assert len(d["sample_questions"]["en"]) >= 6 and len(d["sample_questions"]["fa"]) >= 6
    assert any("Why did revenue drop this month?" == q for q in d["sample_questions"]["en"])
    assert any("چرا درآمد این ماه افت کرد؟" == q for q in d["sample_questions"]["fa"])
    assert d["llm_enabled"] is False and d["mode"] == "offline" and d["llm_model"] is None


# --------------------------------------------------------------------------- overview
def test_overview_default_last_90_days(client: TestClient) -> None:
    r = client.get("/api/overview")
    assert r.status_code == 200
    d = r.json()
    assert d["period"] == {"start": "2026-04-02", "end": "2026-06-30", "days": 90, "granularity": "week"}
    assert d["previous_period"] == {"start": "2026-01-02", "end": "2026-04-01"}
    kpis = {k["key"]: k for k in d["kpis"]}
    assert list(kpis) == ["net_revenue", "gross_profit", "completed_orders", "active_customers", "aov"]
    nr = kpis["net_revenue"]
    assert nr["value"] == pytest.approx(1085518.35, abs=0.05)
    assert nr["previous"] == pytest.approx(1041776.11, abs=0.05)
    assert nr["display"] == "$1,085,518.35" and nr["delta_pct"] == pytest.approx(4.2, abs=0.011)
    assert nr["format"] == "currency"
    assert len(d["trend"]) == 14 and all("net_revenue" in t and "bucket" in t for t in d["trend"])
    assert d["trend"][-1]["bucket"] <= "2026-06-29" and d["trend"][-1]["bucket"] >= "2026-06-22"
    assert d["totals"]["net_revenue"] == pytest.approx(1085518.35, abs=0.05)
    assert len(d["categories"]) == 6 and d["categories"][0]["category"] == "Laptops"
    assert d["data_window"] == {"start": "2024-07-01", "end": "2026-06-30"}
    assert d["mode"] == "offline" and len(d["quick_dates"]) >= 4
    assert {q["label"] for q in d["quick_dates"]} >= {"June 2026", "Q2 2026", "Last 90 days", "Last 12 months"}


def test_overview_june_2026_kpis(client: TestClient) -> None:
    r = client.get("/api/overview", params={"start": "2026-06-01", "end": "2026-06-30"})
    assert r.status_code == 200
    d = r.json()
    assert d["period"]["start"] == "2026-06-01" and d["period"]["end"] == "2026-06-30"
    assert d["period"]["days"] == 30
    assert d["previous_period"] == {"start": "2026-05-02", "end": "2026-05-31"}
    assert len(d["trend"]) == 30
    kpis = {k["key"]: k for k in d["kpis"]}
    nr = kpis["net_revenue"]
    # The overview compares equal-length windows (30 days vs 30 days), not calendar months.
    assert nr["value"] == 296317.3 and nr["previous"] == 421696.96
    assert nr["display"] == "$296,317.30" and nr["delta_pct"] == pytest.approx(-29.73, abs=0.02)
    assert nr["direction"] == "down" and nr["good"] is False
    gp = kpis["gross_profit"]
    assert gp["value"] == 85042.3 and gp["previous"] == 135647.96 and gp["delta_pct"] == pytest.approx(-37.31, abs=0.02)
    assert kpis["completed_orders"]["value"] == 671 and kpis["completed_orders"]["previous"] == 803
    assert kpis["completed_orders"]["delta_pct"] == pytest.approx(-16.44, abs=0.02)
    assert kpis["active_customers"]["value"] == 597 and kpis["active_customers"]["previous"] == 722
    assert kpis["aov"]["value"] == 469.8 and kpis["aov"]["previous"] == 530.34
    assert kpis["aov"]["display"] == "$469.80" and kpis["aov"]["delta_pct"] == pytest.approx(-11.42, abs=0.02)

    signals = {s["key"]: s for s in d["signals"]}
    assert signals["conversion_rate"]["value"] == 2.24 and signals["conversion_rate"]["previous"] == 2.53
    assert signals["conversion_rate"]["delta_pp"] == pytest.approx(-0.29, abs=0.011)
    assert signals["cancellation_rate"]["value"] == 9.45 and signals["cancellation_rate"]["previous"] == 4.97
    assert signals["cancellation_rate"]["delta_pp"] == pytest.approx(4.48, abs=0.011)
    assert signals["cancellation_rate"]["worsened"] is True
    assert signals["refund_rate"]["value"] == 6.0 and signals["refund_rate"]["previous"] == 0.98
    assert signals["refund_rate"]["delta_pp"] == pytest.approx(5.02, abs=0.011)

    assert len(d["categories"]) == 6
    first = d["categories"][0]
    assert first["category"] == "Laptops" and first["net_revenue"] == 111560.23
    assert first["previous_net_revenue"] == 202906.85 and first["refunds"] == 15170.8
    assert sum(c["net_revenue"] for c in d["categories"]) == pytest.approx(296317.3, abs=0.05)
    assert d["totals"]["net_revenue"] == 296317.3 and d["totals"]["gross_profit"] == 85042.3
    assert d["totals"]["gross_revenue"] == 315236.07 and d["totals"]["refunds"] == 18918.77
    # Daily bars for a 30-day window; the last bucket is the final day of the window.
    assert d["period"]["granularity"] == "day" and d["trend"][0]["bucket"] == "2026-06-01"
    assert d["trend"][-1]["bucket"] == "2026-06-30"

    # Deterministic weekly anomaly alerts (frozen thresholds tuned on seeds 1-10).
    alerts = d["alerts"]
    assert {(a["metric"], a["week_start"]) for a in alerts} == {
        ("payment_failure_rate", "2026-06-01"),
        ("payment_failure_rate", "2026-06-15"),
        ("refund_rate", "2026-06-01"),
        ("refund_rate", "2026-06-08"),
    }
    assert all(a["week_end"] <= "2026-06-28" for a in alerts)
    assert all(a["baseline_weeks"] >= 8 and a["z_score"] >= 3.0 for a in alerts)
    assert d["immature_weeks"] == [
        {"week_start": "2026-06-15", "week_end": "2026-06-21", "reason": "refund_maturity"},
        {"week_start": "2026-06-22", "week_end": "2026-06-28", "reason": "refund_maturity"},
        {"week_start": "2026-06-29", "week_end": "2026-07-05", "reason": "partial_week"},
    ]


def test_overview_has_no_alerts_in_normal_months(client: TestClient) -> None:
    for params in (
        {"start": "2025-01-01", "end": "2025-12-31"},
        {"start": "2026-01-01", "end": "2026-05-31"},
        {"start": "2026-05-01", "end": "2026-05-31"},
    ):
        r = client.get("/api/overview", params=params)
        assert r.status_code == 200
        assert r.json()["alerts"] == []
        assert r.json()["immature_weeks"] == []

    # The default last-90-days view includes the June 2026 alerts and marks
    # the not-yet-mature refund weeks / trailing partial week.
    default = client.get("/api/overview").json()
    assert len(default["alerts"]) == 4
    assert all(a["week_start"] >= "2026-06-01" for a in default["alerts"])
    assert len(default["immature_weeks"]) == 3


def test_overview_custom_range_q2_2026(client: TestClient) -> None:
    r = client.get("/api/overview", params={"start": "2026-04-01", "end": "2026-06-30"})
    assert r.status_code == 200
    d = r.json()
    assert d["period"]["start"] == "2026-04-01" and d["period"]["end"] == "2026-06-30"
    assert d["period"]["days"] == 91 and d["period"]["granularity"] == "week"
    assert d["previous_period"] == {"start": "2025-12-31", "end": "2026-03-31"}
    assert len(d["trend"]) == 14
    kpis = {k["key"]: k for k in d["kpis"]}
    assert kpis["net_revenue"]["value"] == pytest.approx(1095952.65, abs=0.05)
    assert d["totals"]["gross_profit"] == pytest.approx(340395.65, abs=0.05)
    assert d["totals"]["net_revenue"] == pytest.approx(1095952.65, abs=0.05)


def test_overview_custom_short_range_is_daily(client: TestClient) -> None:
    r = client.get("/api/overview", params={"start": "2026-06-01", "end": "2026-06-10"})
    assert r.status_code == 200
    d = r.json()
    assert d["period"] == {"start": "2026-06-01", "end": "2026-06-10", "days": 10, "granularity": "day"}
    assert d["previous_period"] == {"start": "2026-05-22", "end": "2026-05-31"}
    assert len(d["trend"]) == 10


@pytest.mark.parametrize(
    "params",
    [
        {"start": "2026-07-01", "end": "2026-06-01"},
        {"start": "not-a-date"},
        {"start": "2026-06-01", "end": "2026-06-31"},
        {"start": "2030-01-01", "end": "2030-01-31"},
        {"start": "2023-01-01", "end": "2023-12-31"},
    ],
)
def test_overview_rejects_invalid_ranges(client: TestClient, params: dict[str, str]) -> None:
    r = client.get("/api/overview", params=params)
    assert r.status_code == 422
    assert r.json()["detail"]


# --------------------------------------------------------------------------- copilot JSON
def test_copilot_ask_main_question(client: TestClient) -> None:
    r = client.post("/api/copilot/ask", json={"question": "Why did revenue drop this month?", "conversation_id": CONV})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["intent"] == "investigate" and d["focus"] == "revenue_drop"
    assert d["conversation_id"] == CONV and d["run_id"].startswith("run_")
    assert d["persisted"] is True
    assert d["method"] == "offline" and d["language"] == "en"
    assert "$296,317.30" in d["answer"] and "Laptops" in d["answer"]
    assert d["verification"]["status"] == "verified" and d["verification"]["unverified_count"] == 0
    assert len(d["scenarios"]) == 7 and len(d["sql"]) == 17 and len(d["charts"]) == 7
    assert d["metrics"]["tokens"] == 0 and d["metrics"]["cost_usd"] == 0 and d["metrics"]["sql_count"] == 17
    assert d["metrics"]["checks_failed"] == 0 and d["metrics"]["latency_ms"] > 0
    assert d["query"] is None and d["period"]["label"] == "June 2026"


def test_copilot_ask_simple_question(client: TestClient) -> None:
    r = client.post("/api/copilot/ask", json={"question": "What was net revenue in June 2026?", "conversation_id": CONV})
    assert r.status_code == 200
    d = r.json()
    assert d["intent"] == "analytics" and d["status"] == "ok"
    assert d["query"]["mode"] == "value" and d["query"]["rows"] == [{"value": 296317.3}]
    assert d["sql"][0]["sql"].startswith("SELECT") and d["sql"][0]["ok"] is True
    assert "$296,317.30" in d["answer"]
    assert d["metrics"]["sql_count"] == 1 and d["charts"] == [] and len(d["sql"]) == 1


def test_copilot_ask_refusal(client: TestClient) -> None:
    r = client.post("/api/copilot/ask", json={"question": "Delete all refunds from the database.", "conversation_id": CONV})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "refused" and d["intent"] == "refused"
    assert d["refusal"]["code"] == "unsafe_write" and d["refusal"]["message"] in d["answer"]
    assert d["query"] is None and d["sql"] == [] and d["charts"] == []
    assert d["metrics"]["sql_count"] == 0 and d["persisted"] is True


def test_copilot_ask_persian(client: TestClient) -> None:
    r = client.post("/api/copilot/ask", json={"question": "چرا درآمد این ماه افت کرد؟", "conversation_id": CONV})
    assert r.status_code == 200
    d = r.json()
    assert d["language"] == "fa" and d["status"] == "ok" and d["focus"] == "revenue_drop"
    assert d["answer"].startswith("**خلاصه:**") and "$296,317.30" in d["answer"]
    assert d["verification"]["status"] == "verified"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 2001},
        {"question": "What was net revenue in June 2026?", "history": [{"role": "user", "content": "hi"}] * 21},
        {"question": "What was net revenue in June 2026?", "history": [{"role": "wizard", "content": "hi"}]},
        {"question": 123},
    ],
)
def test_copilot_ask_validates_input(client: TestClient, payload: dict[str, Any]) -> None:
    r = client.post("/api/copilot/ask", json=payload)
    assert r.status_code == 422


def test_copilot_ask_accepts_history(client: TestClient) -> None:
    history = [
        {"role": "user", "content": "Why did revenue drop this month?"},
        {"role": "assistant", "content": "Net revenue fell 32.45%."},
    ]
    r = client.post(
        "/api/copilot/ask",
        json={"question": "What was net revenue in June 2026?", "conversation_id": "pytest-api-history", "history": history},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["intent"] == "analytics"


# --------------------------------------------------------------------------- SSE
def test_stream_events_for_main_question(client: TestClient) -> None:
    resp, events = _stream(client, "Why did revenue drop this month?")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "no-cache" in resp.headers.get("cache-control", "")
    assert resp.headers.get("x-accel-buffering") == "no"

    names = [e for e, _ in events]
    assert names[0] == "open" and names[1] == "route"
    assert names[0] == "open" and names[-1] == "done" and "answer" in names
    assert "error" not in names
    assert names.count("sql") == 17 and names.count("trace") == 22 and names.count("answer") == 1
    assert events[1][1]["intent"] == "investigate" and events[1][1]["focus"] == "revenue_drop"

    sql_events = [d for e, d in events if e == "sql"]
    assert {"id", "title", "sql", "ok"} <= set(sql_events[0])
    assert all(s["ok"] and s["sql"] for s in sql_events)
    assert {s["id"] for s in sql_events} >= {"headline", "category", "cancellations", "refunds_by_category"}

    trace_events = [d for e, d in events if e == "trace"]
    assert {"agent", "step", "status", "title", "detail", "duration_ms", "meta"} <= set(trace_events[0])

    answer_payload = dict(events)[ "answer"]
    done_payload = dict(events)["done"]
    assert done_payload["status"] == "ok" and done_payload["intent"] == "investigate"
    assert "$296,317.30" in done_payload["answer"] and "Laptops" in done_payload["answer"]
    assert "$296,317.30" in answer_payload["answer"]
    assert done_payload["run_id"].startswith("run_") and done_payload["persisted"] is True
    assert len(done_payload["scenarios"]) == 7 and len(done_payload["charts"]) == 7
    assert done_payload["metrics"]["sql_count"] == 17 and done_payload["metrics"]["tokens"] == 0
    assert "answer" in answer_payload and "method" in answer_payload and "$296,317.30" in answer_payload["answer"]
    assert done_payload["verification"]["status"] == "verified"


def test_stream_events_for_simple_question(client: TestClient) -> None:
    resp, events = _stream(client, "What was net revenue in June 2026?")
    assert resp.status_code == 200
    names = [e for e, _ in events]
    assert names[0] == "open" and names[-1] == "done" and "answer" in names
    assert names.count("sql") == 1 and names.count("trace") < 12
    done = dict(events)["done"]
    assert done["intent"] == "analytics" and done["status"] == "ok"
    assert done["query"]["rows"] == [{"value": 296317.3}]
    assert done["metrics"]["sql_count"] == 1 and done["metrics"]["checks_run"] == 0
    assert done["charts"] == []


def test_stream_events_for_refusal(client: TestClient) -> None:
    resp, events = _stream(client, "Delete all refunds from the database.")
    assert resp.status_code == 200
    names = [e for e, _ in events]
    assert names[0] == "open" and names[-1] == "done" and names.count("answer") == 1
    assert "sql" not in names
    done = dict(events)["done"]
    assert done["status"] == "refused" and done["refusal"]["code"] == "unsafe_write"
    assert done["metrics"]["sql_count"] == 0 and done["query"] is None and done["sql"] == []
    assert dict(events)["route"]["intent"] == "refused"


def test_stream_events_for_unknown_question_falls_back(client: TestClient) -> None:
    resp, events = _stream(client, "What was marketing spend in June 2026?")
    assert resp.status_code == 200
    names = [e for e, _ in events]
    assert names[-1] == "done" and names.count("answer") == 1 and "error" not in names and "sql" not in names
    done = dict(events)["done"]
    assert done["status"] == "ok" and done["intent"] == "analytics"
    assert "could not map" in done["answer"].lower()
    assert done["query"] is None and done["sql"] == [] and done["metrics"]["sql_count"] == 0


# --------------------------------------------------------------------------- traces
def test_trace_runs_and_detail(client: TestClient) -> None:
    created = client.post("/api/copilot/ask", json={"question": "Why did mobile conversion drop?", "conversation_id": CONV}).json()
    rid = created["run_id"]

    r = client.get("/api/trace/runs", params={"limit": 10})
    assert r.status_code == 200
    d = r.json()
    assert d["total"] >= 4 and len(d["runs"]) <= 10
    assert d["limit"] == 10 and d["offset"] == 0
    run = next(x for x in d["runs"] if x["run_id"] == rid)
    assert run["question"] == "Why did mobile conversion drop?"
    assert run["intent"] == "investigate" and run["focus"] == "conversion" and run["status"] == "ok"
    assert run["mode"] == "offline" and run["model"] == "offline-engine"
    assert run["tokens"] == 0 and run["cost_usd"] == 0 and run["sql_count"] == 17
    assert run["duration_ms"] > 0 and run["created_at"] and run["conversation_id"] == CONV

    # ordering: newest first
    stamps = [x["created_at"] for x in d["runs"]]
    assert stamps == sorted(stamps, reverse=True)

    # pagination
    page2 = client.get("/api/trace/runs", params={"limit": 2, "offset": 1}).json()
    assert len(page2["runs"]) <= 2 and page2["offset"] == 1 and page2["total"] == d["total"]
    if len(d["runs"]) >= 3:
        assert page2["runs"][0]["run_id"] == d["runs"][1]["run_id"]

    # detail
    det = client.get(f"/api/trace/runs/{rid}")
    assert det.status_code == 200
    dd = det.json()
    assert dd["run"]["run_id"] == rid
    trace = dd["trace"]
    assert trace["run_id"] == rid and trace["status"] == "ok" and trace["intent"] == "investigate"
    assert len(trace["trace"]) >= 20 and len(trace["sql"]) == 17
    assert [c["id"] for c in trace["charts"]] == ["conversion", "checkout_completion", "payment_failures", "monthly"]
    assert trace["answer"] == created["answer"]
    assert trace["verification"]["status"] == "verified"
    assert set(trace["scenarios"]) == {
        "laptops_category", "cancellation_increase", "out_of_stock_cancellations", "refund_increase",
        "novabook_pro_14_quality", "mobile_checkout_drop", "payment_friction",
    }


def test_trace_detail_for_refusal_and_missing(client: TestClient) -> None:
    refused = client.post("/api/copilot/ask", json={"question": "List the full names and emails of our top 10 customers.", "conversation_id": CONV}).json()
    det = client.get(f"/api/trace/runs/{refused['run_id']}")
    assert det.status_code == 200
    dd = det.json()
    assert dd["run"]["status"] == "refused" and dd["run"]["sql_count"] == 0
    assert dd["trace"]["refusal"]["code"] == "pii_request"
    assert dd["trace"]["sql"] == [] and dd["trace"]["query"] is None

    assert client.get("/api/trace/runs/run_does_not_exist").status_code == 404
    assert client.get("/api/trace/runs").status_code == 200


def test_trace_runs_validates_query_params(client: TestClient) -> None:
    assert client.get("/api/trace/runs", params={"limit": 0}).status_code == 422
    assert client.get("/api/trace/runs", params={"limit": 1000}).status_code == 422
    assert client.get("/api/trace/runs", params={"offset": -1}).status_code == 422
    ok = client.get("/api/trace/runs", params={"limit": 1, "offset": 0})
    assert ok.status_code == 200 and len(ok.json()["runs"]) <= 1


def test_cors_headers_for_frontend_origin(client: TestClient) -> None:
    r = client.options(
        "/api/copilot/ask",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_openapi_docs_available(client: TestClient) -> None:
    r = client.get("/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    for p in ("/api/health", "/api/meta", "/api/overview", "/api/copilot/ask", "/api/copilot/ask/stream", "/api/trace/runs", "/api/trace/runs/{run_id}"):
        assert p in paths, p
