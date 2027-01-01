"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  ArrowRight,
  Check,
  ChevronDown,
  Clock,
  Code2,
  Coins,
  FlaskConical,
  Layers,
  Lightbulb,
  Plus,
  RefreshCw,
  SendHorizontal,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Waypoints,
  X,
} from "lucide-react";
import { ChartCard } from "@/components/charts";
import { Markdown } from "@/components/markdown";
import { NexusOrb } from "@/components/orb";
import { useI18n } from "@/components/providers";
import { RetrievalPanel, SourceList } from "@/components/sources";
import { TraceTimeline } from "@/components/trace-timeline";
import {
  CopyButton,
  Spinner,
  SqlList,
  StatusChip,
} from "@/components/ui";
import { buildHistory, getMeta, streamCopilot } from "@/lib/api";
import { cn, fmtDateTime, fmtMs, fmtNumber, fmtUsd } from "@/lib/format";
import { localize } from "@/lib/i18n";
import type {
  AskPayload,
  Meta,
  RouteInfo,
  SqlEntry,
  TraceStep,
} from "@/lib/types";

interface Turn {
  id: string;
  question: string;
  status: "streaming" | "done" | "error" | "aborted";
  payload?: AskPayload;
  route?: RouteInfo | null;
  trace: TraceStep[];
  sql: SqlEntry[];
  partialAnswer?: string;
  error?: string;
}

/* ------------------------------------------------------------------ inspector bits */
const SOURCES_BLOCK_RE = /^\*\*(?:Sources|منابع)\*\*\s*$/m;

/** Structured `sources` render the citations; drop the duplicated markdown Sources block. */
function answerWithoutSourcesBlock(text: string): string {
  const match = SOURCES_BLOCK_RE.exec(text);
  return match ? text.slice(0, match.index).trimEnd() : text;
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-line bg-surface-2/40 px-2.5 py-2">
      <p className="text-[10px] text-ink-faint">{label}</p>
      <p className="tabular ltr mt-0.5 text-[13px] font-bold text-ink">{value}</p>
    </div>
  );
}

function Inspector({ turn }: { turn?: Turn }) {
  const { locale, t } = useI18n();

  if (!turn) {
    return (
      <div className="card p-5">
        <h3 className="flex items-center gap-2 text-sm font-bold text-ink">
          <Activity className="h-4 w-4 text-primary" />
          {t("copilot.inspectorTitle")}
        </h3>
        <p className="mt-2 text-xs leading-6 text-ink-soft">{t("copilot.inspectorEmpty")}</p>
      </div>
    );
  }

  const p = turn.payload;
  const route = turn.route ?? p?.route ?? null;
  const trace = turn.trace.length ? turn.trace : (p?.trace ?? []);
  const sql = turn.sql.length ? turn.sql : (p?.sql ?? []);
  const metrics = p?.metrics;
  const verification = p?.verification;
  const scenarios = p?.scenarios ?? [];

  return (
    <div className="card overflow-hidden">
      <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
        <h3 className="flex items-center gap-2 text-sm font-bold text-ink">
          <Activity className="h-4 w-4 text-primary" />
          {t("copilot.inspectorTitle")}
        </h3>
        {p ? (
          <StatusChip status={p.status} />
        ) : (
          <span className="flex items-center gap-1.5 text-[11px] text-ink-faint">
            <Spinner className="h-3 w-3 text-primary" />
            {t("copilot.streaming")}
          </span>
        )}
      </div>

      <div className="space-y-4 p-4">
        {p?.run_id && (
          <p className="text-[11px] text-ink-faint">
            {t("copilot.runId")}: <span className="font-mono ltr inline-block">{p.run_id}</span>
          </p>
        )}

        {route && (
          <div>
            <p className="eyebrow mb-2">{t("copilot.route")}</p>
            <div className="flex flex-wrap gap-1.5">
              <span className="chip chip-strong">{localize(locale, route.intent)}</span>
              {route.focus && route.focus !== "none" && (
                <span className="chip">{localize(locale, route.focus)}</span>
              )}
              <span className="chip tabular">{Math.round((route.confidence ?? 0) * 100)}%</span>
            </div>
            {route.reason && (
              <p className="mt-2 text-[11px] leading-5 text-ink-soft" dir="auto">
                {route.reason}
              </p>
            )}
          </div>
        )}

        {metrics && (
          <div>
            <p className="eyebrow mb-2">{t("copilot.metrics")}</p>
            <div className="grid grid-cols-2 gap-2">
              <Metric label={t("copilot.latency")} value={fmtMs(metrics.latency_ms)} />
              <Metric label={t("copilot.sqlCount")} value={fmtNumber(metrics.sql_count)} />
              <Metric
                label={t("copilot.checks")}
                value={`${Math.max(0, metrics.checks_run - metrics.checks_failed)}/${metrics.checks_run}`}
              />
              <Metric
                label={t("copilot.tokens")}
                value={`${fmtNumber(metrics.tokens)} · ${fmtUsd(metrics.cost_usd)}`}
              />
            </div>
          </div>
        )}

        {verification && verification.status !== "not_applicable" && (
          <div className="rounded-xl border border-line bg-surface-2/40 p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-ink">{t("copilot.verification")}</span>
              <StatusChip status={verification.status} />
            </div>
            <p className="tabular mt-1.5 text-[11px] text-ink-soft">
              {fmtNumber(verification.checked ?? 0)} {t("copilot.checked")} ·{" "}
              {fmtNumber(verification.unverified_count ?? 0)} {t("copilot.unverified")}
              {verification.source_check_only && (
                <>
                  {" · "}
                  {fmtNumber(verification.cited_indices?.length ?? 0)} {t("copilot.citations")}
                </>
              )}
            </p>
            {verification.notes?.slice(0, 2).map((note, i) => (
              <p key={i} className="mt-1 text-[11px] leading-5 text-ink-faint" dir="auto">
                {note}
              </p>
            ))}
          </div>
        )}

        {p?.retrieval && <RetrievalPanel retrieval={p.retrieval} />}

        {scenarios.length > 0 && (
          <div>
            <p className="eyebrow mb-2">{t("copilot.scenarios")}</p>
            <div className="flex flex-wrap gap-1.5">
              {scenarios.map((s) => (
                <span key={s} className="chip chip-good">
                  {localize(locale, s)}
                </span>
              ))}
            </div>
          </div>
        )}

        {trace.length > 0 && (
          <div>
            <p className="eyebrow mb-2">
              {t("copilot.traceSteps")} <span className="text-ink-faint">({trace.length})</span>
            </p>
            <TraceTimeline steps={trace} compact />
          </div>
        )}

        {sql.length > 0 && (
          <div>
            <p className="eyebrow mb-2">
              {t("copilot.sqlLedger")} <span className="text-ink-faint">({sql.length})</span>
            </p>
            <SqlList entries={sql} />
          </div>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ assistant cards */
function AssistantCard({ turn, onAsk }: { turn: Turn; onAsk: (q: string) => void }) {
  const { locale, t } = useI18n();
  const p = turn.payload as AskPayload;
  const [showAllFindings, setShowAllFindings] = useState(false);
  const [showSql, setShowSql] = useState(false);

  const findings = p.findings ?? [];
  const visibleFindings = showAllFindings ? findings : findings.slice(0, 6);
  const refused = p.status === "refused" || p.intent === "refused";
  const route = p.route ?? turn.route ?? null;
  const verification = p.verification;
  const verified = verification?.status && verification.status !== "not_applicable";
  const sources = p.sources ?? [];
  const answerText = sources.length ? answerWithoutSourcesBlock(p.answer) : p.answer;

  return (
    <article className="card-elevated overflow-hidden">
      <header className="flex flex-wrap items-center gap-2 border-b border-line/70 px-4 py-3 sm:px-5">
        <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-primary text-primary-ink shadow-soft">
          <Sparkles className="h-4 w-4" />
        </span>
        <div className="me-1 min-w-0">
          <p className="text-[13px] font-bold leading-5 text-ink">NexusIQ</p>
          <p className="text-[10.5px] text-ink-faint">{fmtDateTime(p.created_at)}</p>
        </div>
        {route && <span className="chip chip-strong">{localize(locale, route.intent)}</span>}
        {route?.focus && route.focus !== "none" && (
          <span className="chip">{localize(locale, route.focus)}</span>
        )}
        {verified && (
          <StatusChip
            status={verification.status}
            label={`${localize(locale, verification.status)} · ${fmtNumber(verification.checked ?? 0)}`}
          />
        )}
        <span className="ms-auto flex items-center gap-1">
          <CopyButton text={p.answer} />
          {p.run_id && (
            <Link href={`/trace?run=${p.run_id}`} className="btn-ghost">
              <Waypoints className="h-3.5 w-3.5" />
              {t("common.viewTrace")}
            </Link>
          )}
        </span>
      </header>

      <div className="space-y-5 px-4 py-4 sm:px-5 sm:py-5">
        {refused ? (
          <div className="space-y-3">
            <div className="flex items-start gap-3 rounded-2xl border border-line bg-surface-2/50 p-4">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-warn/15 text-warn">
                <ShieldAlert className="h-4 w-4" />
              </span>
              <div className="min-w-0">
                <p className="text-sm font-bold text-ink" dir="auto">
                  {p.refusal?.title ?? t("copilot.refusedTitle")}
                </p>
                <p className="mt-1 text-[13px] leading-6 text-ink-soft" dir="auto">
                  {p.refusal?.message ?? p.answer}
                </p>
              </div>
            </div>
            {(p.refusal?.next_steps?.length ?? 0) > 0 && (
              <ul className="space-y-1.5">
                {p.refusal?.next_steps?.map((s, i) => (
                  <li
                    key={i}
                    className="flex items-start gap-2 text-[13px] leading-6 text-ink-soft"
                    dir="auto"
                  >
                    <ArrowRight className="mt-1.5 h-3.5 w-3.5 shrink-0 text-primary rtl:-scale-x-100" />
                    <span>{s}</span>
                  </li>
                ))}
              </ul>
            )}
            {(p.refusal?.suggestions?.length ?? 0) > 0 && (
              <div className="flex flex-wrap gap-2">
                {p.refusal?.suggestions?.slice(0, 4).map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => onAsk(s)}
                    className="cursor-pointer rounded-full border border-line bg-surface px-3 py-1.5 text-[11.5px] text-ink-soft transition-all hover:border-primary/40 hover:text-ink"
                    dir="auto"
                  >
                    {s}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : (
          <Markdown>{answerText}</Markdown>
        )}

        {sources.length > 0 && <SourceList sources={sources} />}

        {p.charts?.length > 0 && (
          <div>
            <p className="eyebrow mb-2 flex items-center gap-1.5">
              <Layers className="h-3.5 w-3.5" />
              {t("copilot.charts")}
            </p>
            <div className="grid gap-3 md:grid-cols-2">
              {p.charts.map((c) => (
                <ChartCard key={c.id} spec={c} />
              ))}
            </div>
          </div>
        )}

        {findings.length > 0 && (
          <div>
            <div className="mb-2 flex items-center justify-between gap-2">
              <p className="eyebrow flex items-center gap-1.5">
                <FlaskConical className="h-3.5 w-3.5" />
                {t("copilot.findings")} <span className="text-ink-faint">({findings.length})</span>
              </p>
              {findings.length > 6 && (
                <button type="button" className="btn-ghost" onClick={() => setShowAllFindings((v) => !v)}>
                  <ChevronDown
                    className={cn("h-3.5 w-3.5 transition-transform", showAllFindings && "rotate-180")}
                  />
                  {showAllFindings ? t("common.showLess") : t("common.showAll")}
                </button>
              )}
            </div>
            <ul className="grid gap-2 md:grid-cols-2">
              {visibleFindings.map((f) => (
                <li key={f.id} className="rounded-xl border border-line bg-surface-2/35 p-3">
                  <div className="flex items-start gap-2">
                    <span
                      className={cn(
                        "mt-1.5 h-2 w-2 shrink-0 rounded-full",
                        f.severity === "critical"
                          ? "bg-bad"
                          : f.severity === "warning"
                            ? "bg-warn"
                            : "bg-primary",
                      )}
                    />
                    <div className="min-w-0">
                      <p className="text-xs font-semibold leading-5 text-ink" dir="auto">
                        {f.title}
                      </p>
                      <p className="mt-1 text-[11.5px] leading-5 text-ink-soft" dir="auto">
                        {f.detail}
                      </p>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}

        {p.hypotheses?.length > 0 && (
          <div>
            <p className="eyebrow mb-2 flex items-center gap-1.5">
              <Lightbulb className="h-3.5 w-3.5" />
              {t("copilot.hypotheses")} <span className="text-ink-faint">({p.hypotheses.length})</span>
            </p>
            <ul className="space-y-2">
              {p.hypotheses.map((h) => (
                <li key={h.key} className="rounded-xl border border-line bg-surface-2/35 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-ink" dir="auto">
                      {localize(locale, h.label)}
                    </span>
                    <span className="flex items-center gap-2">
                      <span className="tabular text-[11px] text-ink-faint">
                        {Math.round(h.confidence)}%
                      </span>
                      <StatusChip status={h.status} />
                    </span>
                  </div>
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-3/60">
                    <div
                      className={cn(
                        "h-full rounded-full",
                        h.status === "supported"
                          ? "bg-good"
                          : h.status === "partially_supported"
                            ? "bg-warn"
                            : "bg-ink-faint/60",
                      )}
                      style={{ width: `${Math.max(4, Math.min(100, h.confidence))}%` }}
                    />
                  </div>
                  <p className="mt-1.5 text-[11.5px] leading-5 text-ink-soft" dir="auto">
                    {h.evidence}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        )}

        {p.next_steps?.length > 0 && (
          <div>
            <p className="eyebrow mb-2 flex items-center gap-1.5">
              <Check className="h-3.5 w-3.5" />
              {t("copilot.nextSteps")}
            </p>
            <ol className="space-y-2">
              {p.next_steps.map((s, i) => (
                <li
                  key={i}
                  className="flex items-start gap-2.5 text-[13px] leading-6 text-ink-soft"
                  dir="auto"
                >
                  <span className="tabular mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary/12 text-[10px] font-bold text-primary">
                    {i + 1}
                  </span>
                  <span>{s}</span>
                </li>
              ))}
            </ol>
          </div>
        )}

        {(p.sql?.length > 0 || (verified && p.intent !== "policy")) && (
          <div className="rounded-2xl border border-line bg-surface-2/30">
            <button
              type="button"
              onClick={() => setShowSql((v) => !v)}
              className="flex w-full cursor-pointer items-center gap-2 px-4 py-3 text-start"
            >
              <ShieldCheck className="h-4 w-4 text-primary" />
              <span className="text-xs font-semibold text-ink">{t("copilot.sqlLedger")}</span>
              <span className="chip tabular">{p.sql?.length ?? 0}</span>
              <span className="ms-auto text-[11px] text-ink-faint">
                {showSql ? t("copilot.hideSql") : t("copilot.showSql")}
              </span>
              <ChevronDown
                className={cn("h-4 w-4 text-ink-faint transition-transform", showSql && "rotate-180")}
              />
            </button>
            {showSql && (
              <div className="space-y-3 border-t border-line px-4 pb-4 pt-3">
                <p className="flex items-start gap-1.5 text-[11px] leading-5 text-ink-soft">
                  <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
                  <span>{t("copilot.sourceNote")}</span>
                </p>
                {verified && (
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-soft">
                    <StatusChip status={verification.status} />
                    <span className="tabular">
                      {fmtNumber(verification.checked ?? 0)} {t("copilot.checked")}
                    </span>
                    <span className="tabular text-ink-faint">
                      · {fmtNumber(verification.unverified_count ?? 0)} {t("copilot.unverified")}
                    </span>
                  </div>
                )}
                <SqlList entries={p.sql ?? []} />
              </div>
            )}
          </div>
        )}
      </div>

      <footer className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line/70 px-4 py-2.5 text-[11px] text-ink-faint sm:px-5">
        <span className="flex items-center gap-1">
          <Clock className="h-3 w-3" />
          <span className="tabular">{fmtMs(p.metrics?.latency_ms ?? 0)}</span>
        </span>
        <span className="flex items-center gap-1">
          <Code2 className="h-3 w-3" />
          <span className="tabular">{p.metrics?.sql_count ?? p.sql?.length ?? 0} SQL</span>
        </span>
        <span className="flex items-center gap-1">
          <Activity className="h-3 w-3" />
          <span className="tabular">
            {fmtNumber(p.metrics?.checks_run ?? 0)} {t("copilot.checks")}
          </span>
        </span>
        <span className="flex items-center gap-1">
          <Coins className="h-3 w-3" />
          <span className="tabular">
            {fmtNumber(p.metrics?.tokens ?? 0)} {t("copilot.tokens")}
          </span>
        </span>
        <span className="ms-auto">{localize(locale, p.method)}</span>
      </footer>
    </article>
  );
}

function StreamingCard({ turn, onRetry }: { turn: Turn; onRetry: (q: string) => void }) {
  const { locale, t } = useI18n();
  const last = turn.trace[turn.trace.length - 1];
  const route = turn.route;
  const streaming = turn.status === "streaming";

  return (
    <article className="card-elevated overflow-hidden">
      <header className="flex flex-wrap items-center gap-2 border-b border-line/70 px-4 py-3 sm:px-5">
        <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-primary text-primary-ink shadow-soft">
          <Sparkles className="h-4 w-4" />
        </span>
        <p className="text-[13px] font-bold text-ink">NexusIQ</p>
        {route && <span className="chip chip-strong">{localize(locale, route.intent)}</span>}
        {route?.focus && route.focus !== "none" && (
          <span className="chip">{localize(locale, route.focus)}</span>
        )}
        {streaming && (
          <span className="ms-auto flex items-center gap-1.5 text-[11px] text-ink-faint">
            <Spinner className="h-3.5 w-3.5 text-primary" />
            {t("copilot.streaming")}
          </span>
        )}
      </header>

      <div className="space-y-3 px-4 py-4 sm:px-5">
        {turn.partialAnswer ? (
          <Markdown>{turn.partialAnswer}</Markdown>
        ) : streaming ? (
          <div className="flex items-center gap-3">
            <span className="flex items-center gap-1">
              <span className="typing-dot" />
              <span className="typing-dot" />
              <span className="typing-dot" />
            </span>
            <span className="text-[13px] text-ink-soft">{t("copilot.thinking")}</span>
          </div>
        ) : null}

        {streaming && last && (
          <div className="flex items-center gap-2 rounded-xl border border-line bg-surface-2/40 px-3 py-2 text-[11px] text-ink-soft">
            <Activity className="h-3.5 w-3.5 text-primary" />
            <span className="chip !px-1.5 !py-0 text-[10px]">{localize(locale, last.agent)}</span>
            <span className="truncate" dir="auto">
              {last.title}
            </span>
            <span className="tabular ms-auto shrink-0 text-ink-faint">
              {turn.trace.length} · {turn.sql.length} SQL
            </span>
          </div>
        )}

        {turn.status === "error" && (
          <div className="rounded-xl border border-bad/30 bg-bad/10 p-3 text-xs text-bad">
            <p className="font-semibold">{t("copilot.errorTitle")}</p>
            <p className="mt-1 break-words" dir="auto">
              {turn.error}
            </p>
            <button
              type="button"
              className="btn-secondary mt-2 !px-3 !py-1.5 text-xs"
              onClick={() => onRetry(turn.question)}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {t("common.retry")}
            </button>
          </div>
        )}

        {turn.status === "aborted" && (
          <div className="flex items-center gap-2 text-xs text-ink-faint">
            <Square className="h-3.5 w-3.5" />
            {t("copilot.stopped")}
          </div>
        )}
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ page */
export default function CopilotPage() {
  const { locale, t } = useI18n();
  const [meta, setMeta] = useState<Meta | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [inspectorId, setInspectorId] = useState<string | null>(null);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [portalReady, setPortalReady] = useState(false);
  const conversationIdRef = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    getMeta()
      .then(setMeta)
      .catch(() => {});
    const q = new URLSearchParams(window.location.search).get("q");
    if (q) setInput(q);
    setPortalReady(true);
  }, []);

  useEffect(() => {
    const el = taRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [input]);

  useEffect(() => {
    if (turns.length) bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  // Inspector sheet (mobile / tablet): Escape closes, page scroll is locked.
  useEffect(() => {
    if (!inspectorOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setInspectorOpen(false);
    };
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [inspectorOpen]);

  const busy = turns.some((turn) => turn.status === "streaming");

  const updateTurn = useCallback((id: string, patch: (turn: Turn) => Partial<Turn>) => {
    setTurns((prev) => prev.map((turn) => (turn.id === id ? { ...turn, ...patch(turn) } : turn)));
  }, []);

  const submit = useCallback(
    async (raw?: string) => {
      const question = (raw ?? input).trim();
      if (!question) return;
      if (turns.some((turn) => turn.status === "streaming")) return;

      const history = buildHistory(
        turns.map((turn) => ({
          question: turn.question,
          answer: turn.payload?.answer,
          status: turn.status === "done" ? "done" : turn.status,
        })),
      );

      const id = `t_${Date.now()}`;
      const controller = new AbortController();
      abortRef.current = controller;
      setInput("");
      setInspectorId(id);
      setTurns((prev) => [
        ...prev,
        { id, question, status: "streaming", trace: [], sql: [] },
      ]);

      try {
        await streamCopilot(
          { question, conversation_id: conversationIdRef.current, history },
          {
            onOpen: (data) => {
              if (data.conversation_id) conversationIdRef.current = data.conversation_id;
            },
            onRoute: (route) => updateTurn(id, () => ({ route })),
            onTrace: (step) => updateTurn(id, (turn) => ({ trace: [...turn.trace, step] })),
            onSql: (entry) => updateTurn(id, (turn) => ({ sql: [...turn.sql, entry] })),
            onAnswer: (data) => updateTurn(id, () => ({ partialAnswer: data.answer })),
            onDone: (payload) =>
              updateTurn(id, (turn) => ({
                status: payload.status === "error" ? "error" : "done",
                payload,
                route: payload.route ?? turn.route ?? null,
                trace: payload.trace?.length ? payload.trace : turn.trace,
                sql: payload.sql?.length ? payload.sql : turn.sql,
                partialAnswer: payload.answer,
                error: (payload as { error?: string }).error,
              })),
            onError: (data) =>
              updateTurn(id, () => ({ status: "error", error: data.message ?? "Error" })),
          },
          controller.signal,
        );
      } catch (err) {
        if ((err as Error)?.name === "AbortError") {
          updateTurn(id, (turn) => ({ status: turn.payload ? "done" : "aborted" }));
        } else {
          updateTurn(id, () => ({
            status: "error",
            error: err instanceof Error ? err.message : String(err),
          }));
        }
      } finally {
        abortRef.current = null;
      }
    },
    [input, turns, updateTurn],
  );

  function stop() {
    abortRef.current?.abort();
  }

  function newChat() {
    abortRef.current?.abort();
    setTurns([]);
    setInspectorId(null);
    setInspectorOpen(false);
    setInput("");
    conversationIdRef.current = null;
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  const samples = meta?.sample_questions?.[locale] ?? [];
  const inspected = turns.find((turn) => turn.id === inspectorId) ?? turns[turns.length - 1];

  const orbChips =
    locale === "fa"
      ? ["افت 32.5% درآمد", "17 کوئری SQL", "150 عدد با منبع مشخص", "7 الگوی عمدی"]
      : ["−32.5% revenue", "17 SQL queries", "150 numbers with a source", "7 planted patterns"];

  return (
    <>
      <div className="animate-rise space-y-5">
        {/* header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">{t("copilot.eyebrow")}</p>
          <h1 className="mt-1 text-2xl font-extrabold tracking-tight text-ink sm:text-[30px]">
            {t("copilot.title")}
          </h1>
          <p className="mt-1.5 max-w-2xl text-[13px] leading-6 text-ink-soft">{t("copilot.subtitle")}</p>
        </div>
        {turns.length > 0 && (
          <button type="button" className="btn-secondary !px-3 !py-2 text-xs" onClick={newChat}>
            <Plus className="h-4 w-4" />
            {t("common.newChat")}
          </button>
        )}
      </div>

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_360px]">
        {/* chat column */}
        <div className="min-w-0 space-y-4">
          {turns.length === 0 && (
            <section className="card-elevated relative overflow-hidden p-5 sm:p-8">
              <div className="aurora" aria-hidden>
                <span />
                <span />
                <span />
              </div>
              <div className="relative z-10 grid items-center gap-6 md:grid-cols-[minmax(0,1fr)_auto]">
                <div className="min-w-0">
                  <p className="eyebrow flex items-center gap-1.5">
                    <Sparkles className="h-3.5 w-3.5 text-primary" />
                    {t("copilot.eyebrow")}
                  </p>
                  <h2 className="mt-2 text-2xl font-extrabold leading-tight tracking-tight text-ink sm:text-3xl">
                    {t("copilot.heroTitle")}
                  </h2>
                  <p className="mt-2 max-w-xl text-[13.5px] leading-7 text-ink-soft">
                    {t("copilot.heroSubtitle")}
                  </p>

                  {samples.length > 0 && (
                    <div className="mt-5">
                      <p className="eyebrow mb-2">{t("copilot.sampleTitle")}</p>
                      <div className="grid gap-2 sm:grid-cols-2">
                        {samples.map((q, i) => (
                          <button
                            key={q}
                            type="button"
                            onClick={() => submit(q)}
                            className={cn(
                              "group flex cursor-pointer items-center gap-2.5 rounded-xl border border-line bg-surface/70 px-3 py-2.5 text-start text-xs leading-5 text-ink-soft transition-all duration-200 hover:-translate-y-0.5 hover:border-primary/45 hover:bg-surface-2/70 hover:text-ink",
                              i === 0 && "sm:col-span-2",
                            )}
                            dir="auto"
                          >
                            <span
                              className={cn(
                                "flex h-6 w-6 shrink-0 items-center justify-center rounded-lg text-[10px] font-bold",
                                i === 0
                                  ? "bg-primary text-primary-ink"
                                  : "bg-primary/10 text-primary",
                              )}
                            >
                              {i === 0 ? <Sparkles className="h-3.5 w-3.5" /> : i + 1}
                            </span>
                            <span className="min-w-0">{q}</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
                <div className="mx-auto hidden md:block">
                  <NexusOrb chips={orbChips} />
                </div>
              </div>
            </section>
          )}

          {turns.map((turn) => (
            <div key={turn.id} className="animate-rise space-y-3">
              <div className="flex">
                <div
                  className="ms-auto max-w-[88%] rounded-2xl rounded-se-md bg-primary px-4 py-2.5 text-[13.5px] leading-7 text-primary-ink shadow-soft"
                  dir="auto"
                >
                  {turn.question}
                </div>
              </div>
              {turn.payload ? (
                <AssistantCard turn={turn} onAsk={submit} />
              ) : (
                <StreamingCard turn={turn} onRetry={submit} />
              )}
            </div>
          ))}

          <div ref={bottomRef} />

          {/* composer */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
            className={cn(
              "card-glass p-2.5",
              turns.length > 0 && "sticky bottom-20 z-20 lg:bottom-3",
            )}
          >
            <div className="flex items-end gap-2">
              <textarea
                ref={taRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                rows={1}
                placeholder={t("copilot.placeholder")}
                className="input max-h-44 min-h-[46px] flex-1 resize-none border-transparent bg-transparent px-2 py-2 shadow-none focus:shadow-none"
                dir="auto"
              />
              {busy ? (
                <button
                  type="button"
                  onClick={stop}
                  className="btn-secondary !px-3 !py-2.5"
                  title={t("copilot.stopTitle")}
                  aria-label={t("copilot.stopTitle")}
                >
                  <Square className="h-4 w-4" />
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!input.trim()}
                  className="btn-primary !px-3.5 !py-2.5"
                  title={t("common.send")}
                  aria-label={t("common.send")}
                >
                  <SendHorizontal className="h-4 w-4 rtl:-scale-x-100" />
                </button>
              )}
            </div>
            <div className="flex items-center justify-between gap-2 px-2 pt-1.5 text-[10.5px] text-ink-faint">
              <span>{t("copilot.hint")}</span>
              {busy && (
                <span className="flex items-center gap-1.5 text-primary">
                  <Spinner className="h-3 w-3" />
                  {t("copilot.streaming")}
                </span>
              )}
            </div>
          </form>
        </div>

        {/* inspector — desktop */}
        <aside className="hidden xl:sticky xl:top-24 xl:block">
          <Inspector turn={inspected} />
        </aside>
      </div>
      </div>

      {/* inspector — floating trigger + bottom sheet (portaled so they sit above the shell) */}
      {portalReady &&
        createPortal(
          <>
            {turns.length > 0 && !inspectorOpen && (
              <button
                type="button"
                onClick={() => setInspectorOpen(true)}
                className="btn-primary fixed bottom-44 end-4 z-40 !rounded-full !px-4 !py-2.5 text-xs shadow-card xl:hidden"
              >
                <Activity className="h-4 w-4" />
                {t("copilot.inspectorTitle")}
                <span className="chip tabular !border-transparent !bg-black/15 !text-current">
                  {inspected?.payload?.trace?.length ?? inspected?.trace.length ?? 0}
                </span>
              </button>
            )}

            {inspectorOpen && (
              <div className="fixed inset-0 z-50 xl:hidden" role="dialog" aria-modal="true">
                <button
                  type="button"
                  aria-label={t("common.close")}
                  onClick={() => setInspectorOpen(false)}
                  className="absolute inset-0 h-full w-full cursor-default bg-black/55 backdrop-blur-sm"
                />
                <div className="animate-rise absolute inset-x-0 bottom-0 max-h-[88dvh] overflow-y-auto rounded-t-3xl border-t border-line bg-surface px-3 pb-8 pt-1 shadow-card">
                  <div className="relative mb-2 flex h-9 items-center justify-center">
                    <span className="h-1 w-10 rounded-full bg-line-strong" aria-hidden />
                    <button
                      type="button"
                      onClick={() => setInspectorOpen(false)}
                      aria-label={t("common.close")}
                      className="btn-ghost absolute end-0 top-1/2 -translate-y-1/2"
                    >
                      <X className="h-4 w-4" />
                      {t("common.close")}
                    </button>
                  </div>
                  <Inspector turn={inspected} />
                </div>
              </div>
            )}
          </>,
          document.body,
        )}
    </>
  );
}
