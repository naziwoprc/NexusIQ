"""Pydantic request/response schemas for the NexusIQ API."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=20)

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("question must not be blank")
        return v


class RunSummary(BaseModel):
    run_id: str
    conversation_id: str
    question: str
    intent: str | None = None
    focus: str | None = None
    status: str
    mode: str
    model: str | None = None
    duration_ms: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    sql_count: int = 0
    created_at: str


class RunListResponse(BaseModel):
    runs: list[RunSummary]
    total: int
    limit: int
    offset: int


class RunDetailResponse(BaseModel):
    run: RunSummary
    trace: dict[str, Any]


class MetaResponse(BaseModel):
    app: str
    data_window: dict[str, str]
    latest_month: str
    previous_month: str
    categories: list[str]
    regions: list[str]
    segments: list[str]
    devices: list[str]
    metric_definitions: dict[str, str]
    sample_questions: dict[str, list[str]]
    llm_enabled: bool
    llm_model: str | None = None
    mode: str


class HealthResponse(BaseModel):
    status: str
    app: str
    database: bool
    llm_enabled: bool
    mode: str
