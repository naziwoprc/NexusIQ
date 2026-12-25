"""NexusIQ FastAPI application: Overview KPIs, Copilot (JSON + SSE) and run traces."""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, text

from app.agents.analytics import DEFINITIONS
from app.agents.graph import run_copilot
from app.agents.timeparse import latest_month, previous_month
from app.api.schemas import (
    AskRequest,
    HealthResponse,
    HistoryMessage,
    MetaResponse,
    RunDetailResponse,
    RunListResponse,
    RunSummary,
)
from app.config import settings
from app.data.constants import CATEGORIES, DATA_END, DATA_START, DEVICES, REGIONS, SEGMENTS
from app.db import Base, SessionLocal, engine
from app.models import CopilotRun
from app.services.kpi import get_overview

logger = logging.getLogger("nexusiq")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

SAMPLE_QUESTIONS: dict[str, list[str]] = {
    "en": [
        "Why did revenue drop this month?",
        "What was net revenue in June 2026 vs May 2026?",
        "What was gross profit in Q2 2026?",
        "Which category generated the most revenue in June 2026?",
        "Why did laptop refunds increase?",
        "Why did mobile conversion drop?",
        "How did cancellations change in June 2026?",
        "Show monthly net revenue over the last 12 months",
    ],
    "fa": [
        "چرا درآمد این ماه افت کرد؟",
        "درآمد خالص ژوئن 2026 در مقایسه با مه 2026 چقدر بود؟",
        "سود ناخالص سه‌ماهه دوم 2026 چقدر بود؟",
        "کدام دسته کالا بیشترین درآمد را در ژوئن 2026 داشت؟",
        "چرا بازپرداخت لپ‌تاپ‌ها افزایش یافت؟",
        "چرا نرخ تبدیل موبایل افت کرد؟",
        "لغو سفارش‌ها در ژوئن 2026 چه تغییری کرد؟",
        "روند ماهانه درآمد خالص ۱۲ ماه گذشته را نشان بده",
    ],
}

QUICK_DATES = [
    {"label": "Last 30 days", "start": "2026-06-01", "end": "2026-06-30"},
    {"label": "June 2026", "start": "2026-06-01", "end": "2026-06-30"},
    {"label": "Q2 2026", "start": "2026-04-01", "end": "2026-06-30"},
    {"label": "Last 90 days", "start": "2026-04-02", "end": "2026-06-30"},
    {"label": "Last 12 months", "start": "2025-07-01", "end": "2026-06-30"},
    {"label": "Full window", "start": DATA_START.isoformat(), "end": DATA_END.isoformat()},
]


def _ensure_schema_and_seed() -> None:
    try:
        Base.metadata.create_all(bind=engine)
    except Exception as exc:  # database might still be starting
        logger.warning("Could not create bookkeeping tables on startup: %s", exc)
        return
    if settings.auto_seed:
        try:
            from app.data.seed import seed_database, warehouse_is_empty
            import psycopg

            dsn = settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
            with psycopg.connect(dsn) as conn:
                empty = warehouse_is_empty(conn)
            if empty:
                logger.info("AUTO_SEED is on and the warehouse is empty: seeding synthetic data ...")
                seed_database()
        except Exception as exc:
            logger.warning("AUTO_SEED failed: %s", exc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    _ensure_schema_and_seed()
    yield


app = FastAPI(
    title="NexusIQ API",
    description=(
        "AI analytics copilot for the TechStore warehouse: overview KPIs, a LangGraph copilot "
        "(Router → Analytics / Investigator → Synthesizer → Verifier) with guarded read-only SQL, and run traces."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _mode() -> str:
    return "llm" if settings.llm_enabled else "offline"


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


# --------------------------------------------------------------------------- system
@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    db_ok = False
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False
    return HealthResponse(status="ok" if db_ok else "degraded", app=settings.app_name, database=db_ok, llm_enabled=settings.llm_enabled, mode=_mode())


@app.get("/api/meta", response_model=MetaResponse)
def meta() -> MetaResponse:
    cur, prev = latest_month(), previous_month()
    return MetaResponse(
        app=settings.app_name,
        data_window={"start": DATA_START.isoformat(), "end": DATA_END.isoformat()},
        latest_month=cur.label,
        previous_month=prev.label,
        categories=list(CATEGORIES),
        regions=list(REGIONS),
        segments=list(SEGMENTS),
        devices=list(DEVICES),
        metric_definitions=DEFINITIONS,
        sample_questions=SAMPLE_QUESTIONS,
        llm_enabled=settings.llm_enabled,
        llm_model=settings.llm_model if settings.llm_enabled else None,
        mode=_mode(),
    )


@app.get("/api/overview")
def overview(start: str | None = Query(default=None, description="YYYY-MM-DD (inclusive)"), end: str | None = Query(default=None, description="YYYY-MM-DD (inclusive)")) -> dict[str, Any]:
    try:
        data = get_overview(start, end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    data["quick_dates"] = QUICK_DATES
    data["mode"] = _mode()
    return data


# --------------------------------------------------------------------------- copilot
@app.post("/api/copilot/ask")
def copilot_ask(req: AskRequest) -> dict[str, Any]:
    history = [m.model_dump() for m in req.history][-settings.max_history_messages:]
    return run_copilot(req.question, req.conversation_id, history)


@app.post("/api/copilot/ask/stream")
async def copilot_ask_stream(req: AskRequest) -> StreamingResponse:
    """Server-Sent Events: route, trace, sql (one per query), answer, done (or error)."""
    history = [m.model_dump() for m in req.history][-settings.max_history_messages:]
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def emitter(event: str, data: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, (event, data))

    async def worker() -> None:
        try:
            await asyncio.to_thread(run_copilot, req.question, req.conversation_id, history, emitter)
        except Exception as exc:  # pragma: no cover - run_copilot already guards
            loop.call_soon_threadsafe(queue.put_nowait, ("error", {"message": str(exc)[:300]}))
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    async def event_stream() -> AsyncIterator[str]:
        task = asyncio.create_task(worker())
        try:
            yield _sse("open", {"conversation_id": req.conversation_id, "mode": _mode()})
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                if item is None:
                    break
                event, data = item
                yield _sse(event, data)
                if event in ("done", "error"):
                    # keep draining until worker signals completion
                    pass
            await task
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------- traces
def _summary(row: CopilotRun) -> RunSummary:
    return RunSummary(
        run_id=row.run_id, conversation_id=row.conversation_id, question=row.question, intent=row.intent,
        focus=row.focus, status=row.status, mode=row.mode, model=row.model, duration_ms=int(row.duration_ms or 0),
        tokens=int(row.tokens_in or 0) + int(row.tokens_out or 0), cost_usd=float(row.cost_usd or 0.0),
        sql_count=int(row.sql_count or 0), created_at=row.created_at.isoformat() if row.created_at else "",
    )


@app.get("/api/trace/runs", response_model=RunListResponse)
def trace_runs(limit: int = Query(default=25, ge=1, le=200), offset: int = Query(default=0, ge=0)) -> RunListResponse:
    try:
        with SessionLocal() as db:
            total = db.execute(select(func.count()).select_from(CopilotRun)).scalar_one()
            rows = db.execute(
                select(CopilotRun).order_by(CopilotRun.created_at.desc(), CopilotRun.run_id.desc()).limit(limit).offset(offset)
            ).scalars().all()
            return RunListResponse(runs=[_summary(r) for r in rows], total=int(total), limit=limit, offset=offset)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Trace store unavailable: {type(exc).__name__}") from exc


@app.get("/api/trace/runs/{run_id}", response_model=RunDetailResponse)
def trace_run(run_id: str) -> RunDetailResponse:
    try:
        with SessionLocal() as db:
            row = db.get(CopilotRun, run_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Trace store unavailable: {type(exc).__name__}") from exc
    if row is None:
        raise HTTPException(status_code=404, detail="run not found")
    return RunDetailResponse(run=_summary(row), trace=row.trace or {})
