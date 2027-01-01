"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  ChevronDown,
  Clock,
  Code2,
  Coins,
  ListTree,
  MessageSquare,
  RefreshCw,
  ShieldCheck,
  Waypoints,
} from "lucide-react";
import { Markdown } from "@/components/markdown";
import { useI18n } from "@/components/providers";
import { RetrievalPanel, SourceList } from "@/components/sources";
import { TraceTimeline } from "@/components/trace-timeline";
import {
  EmptyState,
  ErrorBox,
  Skeleton,
  Spinner,
  SqlList,
  StatusChip,
} from "@/components/ui";
import { getTraceRun, getTraceRuns } from "@/lib/api";
import { cn, fmtDateTime, fmtMs, fmtNumber, fmtUsd } from "@/lib/format";
import { localize } from "@/lib/i18n";
import type { AskPayload, RunDetail, RunSummary } from "@/lib/types";

function StatCard({
  icon,
  label,
  value,
}: {
  icon: React.ReactNode;
  label: string;
  value: string;
}) {
  return (
    <div className="card flex items-center gap-3 p-3.5">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/12 text-primary">
        {icon}
      </span>
      <div className="min-w-0">
        <p className="text-[11px] text-ink-faint">{label}</p>
        <p className="tabular ltr truncate text-[15px] font-bold text-ink">{value}</p>
      </div>
    </div>
  );
}

export default function TracePage() {
  const { locale, t } = useI18n();
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [answerOpen, setAnswerOpen] = useState(false);
  const selectedRef = useRef<string | null>(null);

  const loadDetail = useCallback(async (runId: string) => {
    setLoadingDetail(true);
    setDetailError(null);
    try {
      const res = await getTraceRun(runId);
      setDetail(res);
    } catch (e) {
      setDetailError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  const selectRun = useCallback(
    (runId: string) => {
      selectedRef.current = runId;
      setSelectedId(runId);
      setAnswerOpen(false);
      loadDetail(runId);
    },
    [loadDetail],
  );

  const loadRuns = useCallback(
    async (keepSelection = false) => {
      setLoadingRuns(true);
      setRunsError(null);
      try {
        const res = await getTraceRuns(60, 0);
        setRuns(res.runs);
        setTotal(res.total);
        if (keepSelection && selectedRef.current) {
          const stillThere = res.runs.some((r) => r.run_id === selectedRef.current);
          if (stillThere) {
            loadDetail(selectedRef.current);
            return;
          }
        }
        if (!selectedRef.current && res.runs.length) {
          selectRun(res.runs[0].run_id);
        } else if (res.runs.length) {
          selectRun(res.runs[0].run_id);
        } else {
          setDetail(null);
          setSelectedId(null);
        }
      } catch (e) {
        setRunsError(e instanceof Error ? e.message : String(e));
      } finally {
        setLoadingRuns(false);
      }
    },
    [loadDetail, selectRun],
  );

  useEffect(() => {
    const runParam = new URLSearchParams(window.location.search).get("run");
    if (runParam) {
      selectedRef.current = runParam;
      setSelectedId(runParam);
    }
    loadRuns(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const payload = detail?.trace as Partial<AskPayload> | undefined;
  const steps = payload?.trace ?? [];
  const sql = payload?.sql ?? [];
  const metrics = payload?.metrics;
  const verification = payload?.verification;
  const scenarios = payload?.scenarios ?? [];
  const sources = payload?.sources ?? [];
  const retrieval = payload?.retrieval ?? null;
  const answer = payload?.answer ?? "";

  return (
    <div className="animate-rise space-y-5">
      {/* header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">{t("trace.eyebrow")}</p>
          <h1 className="mt-1 text-2xl font-extrabold tracking-tight text-ink sm:text-[30px]">
            {t("trace.title")}
          </h1>
          <p className="mt-1.5 max-w-2xl text-[13px] leading-6 text-ink-soft">{t("trace.subtitle")}</p>
        </div>
        <button
          type="button"
          className="btn-secondary !px-3 !py-2 text-xs"
          onClick={() => loadRuns(true)}
          disabled={loadingRuns}
        >
          <RefreshCw className={cn("h-4 w-4", loadingRuns && "animate-spin-slow")} />
          {t("common.refresh")}
        </button>
      </div>

      <div className="grid items-start gap-5 lg:grid-cols-[340px_minmax(0,1fr)]">
        {/* ---------------------------------------------------------- runs list */}
        <aside className="card overflow-hidden lg:sticky lg:top-24">
          <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
            <h2 className="flex items-center gap-2 text-sm font-bold text-ink">
              <ListTree className="h-4 w-4 text-primary" />
              {t("trace.runs")}
            </h2>
            <span className="chip tabular">
              {fmtNumber(total)} {t("trace.runsCount")}
            </span>
          </div>

          {loadingRuns && !runs.length && (
            <div className="space-y-2 p-3">
              {Array.from({ length: 6 }).map((_, i) => (
                <Skeleton key={i} className="h-20" />
              ))}
            </div>
          )}

          {runsError && !runs.length && (
            <ErrorBox className="m-3" message={runsError} onRetry={() => loadRuns(false)} />
          )}

          {!loadingRuns && !runsError && !runs.length && (
            <EmptyState icon={<Waypoints className="h-5 w-5" />} title={t("trace.empty")} />
          )}

          {runs.length > 0 && (
            <ul className="max-h-[70vh] divide-y divide-line overflow-auto">
              {runs.map((run) => {
                const active = run.run_id === selectedId;
                return (
                  <li key={run.run_id}>
                    <button
                      type="button"
                      onClick={() => selectRun(run.run_id)}
                      className={cn(
                        "block w-full cursor-pointer px-4 py-3 text-start transition-colors",
                        active ? "bg-primary/10" : "hover:bg-surface-2/60",
                      )}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p
                          className="line-clamp-2 text-[12.5px] font-medium leading-5 text-ink"
                          dir="auto"
                        >
                          {run.question}
                        </p>
                        {active && <span className="mt-1 h-2 w-2 shrink-0 rounded-full bg-primary" />}
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        <StatusChip status={run.status} />
                        {run.intent && <span className="chip">{localize(locale, run.intent)}</span>}
                        {run.sql_count > 0 && (
                          <span className="chip tabular">{run.sql_count} SQL</span>
                        )}
                      </div>
                      <div className="mt-1.5 flex items-center justify-between text-[10.5px] text-ink-faint">
                        <span>{fmtDateTime(run.created_at)}</span>
                        <span className="tabular">{fmtMs(run.duration_ms)}</span>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </aside>

        {/* ---------------------------------------------------------- detail */}
        <div className="min-w-0 space-y-4">
          {detailError && (
            <ErrorBox
              message={detailError}
              onRetry={() => selectedId && loadDetail(selectedId)}
            />
          )}

          {loadingDetail && !detail && (
            <div className="space-y-4">
              <Skeleton className="h-32" />
              <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
                {Array.from({ length: 4 }).map((_, i) => (
                  <Skeleton key={i} className="h-20" />
                ))}
              </div>
              <Skeleton className="h-72" />
            </div>
          )}

          {!loadingDetail && !detail && !detailError && (
            <div className="card">
              <EmptyState
                icon={<Waypoints className="h-5 w-5" />}
                title={t("trace.selectRun")}
                subtitle={t("trace.emptyDetail")}
              />
            </div>
          )}

          {detail && (
            <>
              {/* summary */}
              <section className="card-elevated overflow-hidden">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line/70 px-4 py-4 sm:px-5">
                  <div className="min-w-0">
                    <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                      <StatusChip status={detail.run.status} />
                      {detail.run.intent && (
                        <span className="chip chip-strong">{localize(locale, detail.run.intent)}</span>
                      )}
                      {detail.run.focus && detail.run.focus !== "none" && (
                        <span className="chip">{localize(locale, detail.run.focus)}</span>
                      )}
                      <span className="chip">{localize(locale, detail.run.mode)}</span>
                      {detail.run.model && <span className="chip ltr">{detail.run.model}</span>}
                    </div>
                    <h2
                      className="text-base font-bold leading-7 tracking-tight text-ink sm:text-lg"
                      dir="auto"
                    >
                      {detail.run.question}
                    </h2>
                    <p className="mt-1 text-[11px] text-ink-faint">
                      <span className="font-mono ltr inline-block">{detail.run.run_id}</span> ·{" "}
                      {fmtDateTime(detail.run.created_at)}
                    </p>
                  </div>
                  {loadingDetail && (
                    <span className="flex items-center gap-1.5 text-[11px] text-ink-faint">
                      <Spinner className="h-3.5 w-3.5 text-primary" />
                      {t("common.loading")}
                    </span>
                  )}
                </div>

                {answer && (
                  <div>
                    <button
                      type="button"
                      onClick={() => setAnswerOpen((v) => !v)}
                      className="flex w-full cursor-pointer items-center gap-2 px-4 py-2.5 text-start text-xs font-semibold text-ink transition-colors hover:bg-surface-2/50 sm:px-5"
                    >
                      <MessageSquare className="h-4 w-4 text-primary" />
                      {t("trace.answer")}
                      <span className="ms-auto text-[11px] font-normal text-ink-faint">
                        {answerOpen ? t("trace.hideAnswer") : t("trace.showAnswer")}
                      </span>
                      <ChevronDown
                        className={cn("h-4 w-4 text-ink-faint transition-transform", answerOpen && "rotate-180")}
                      />
                    </button>
                    {answerOpen && (
                      <div className="border-t border-line px-4 py-4 sm:px-5">
                        <Markdown>{answer}</Markdown>
                      </div>
                    )}
                  </div>
                )}
              </section>

              {/* metrics */}
              {metrics && (
                <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
                  <StatCard
                    icon={<Clock className="h-4 w-4" />}
                    label={t("copilot.latency")}
                    value={fmtMs(metrics.latency_ms)}
                  />
                  <StatCard
                    icon={<Code2 className="h-4 w-4" />}
                    label={t("copilot.sqlCount")}
                    value={fmtNumber(metrics.sql_count)}
                  />
                  <StatCard
                    icon={<Coins className="h-4 w-4" />}
                    label={t("copilot.tokens")}
                    value={`${fmtNumber(metrics.tokens)} · ${fmtUsd(metrics.cost_usd)}`}
                  />
                  <StatCard
                    icon={<Activity className="h-4 w-4" />}
                    label={t("copilot.checks")}
                    value={`${Math.max(0, metrics.checks_run - metrics.checks_failed)}/${metrics.checks_run}`}
                  />
                </div>
              )}

              {/* verification + scenarios */}
              {(verification && verification.status !== "not_applicable") || scenarios.length > 0 ? (
                <section className="card space-y-4 p-4 sm:p-5">
                  {verification && verification.status !== "not_applicable" && (
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <ShieldCheck className="h-4 w-4 text-primary" />
                        <span className="text-xs font-semibold text-ink">{t("trace.verification")}</span>
                        <StatusChip status={verification.status} />
                        <span className="tabular text-[11px] text-ink-soft">
                          {fmtNumber(verification.checked ?? 0)} {t("copilot.checked")} ·{" "}
                          {fmtNumber(verification.unverified_count ?? 0)} {t("copilot.unverified")}
                          {verification.source_check_only && (
                            <>
                              {" · "}
                              {fmtNumber(verification.cited_indices?.length ?? 0)}{" "}
                              {t("copilot.citations")}
                            </>
                          )}
                        </span>
                      </div>
                      {verification.notes?.length ? (
                        <ul className="mt-2 space-y-1">
                          {verification.notes.map((note, i) => (
                            <li key={i} className="text-[11.5px] leading-5 text-ink-soft" dir="auto">
                              {note}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                    </div>
                  )}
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
                </section>
              ) : null}

              {/* policy retrieval + cited sources (policy / hybrid routes) */}
              {retrieval && (
                <section className="card p-4 sm:p-5">
                  <RetrievalPanel retrieval={retrieval} />
                </section>
              )}

              {sources.length > 0 && (
                <section className="card p-4 sm:p-5">
                  <SourceList sources={sources} />
                </section>
              )}

              {/* timeline */}
              <section className="card p-4 sm:p-5">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <h3 className="flex items-center gap-2 text-sm font-bold text-ink">
                    <Activity className="h-4 w-4 text-primary" />
                    {t("trace.steps")}
                    <span className="chip tabular">{steps.length}</span>
                  </h3>
                  <span className="text-[11px] text-ink-faint">
                    {localize(locale, detail.run.mode)}
                  </span>
                </div>
                {steps.length ? (
                  <TraceTimeline steps={steps} />
                ) : (
                  <p className="text-xs text-ink-faint">{t("common.noData")}</p>
                )}
              </section>

              {/* SQL ledger */}
              <section className="card p-4 sm:p-5">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <h3 className="flex items-center gap-2 text-sm font-bold text-ink">
                    <Code2 className="h-4 w-4 text-primary" />
                    {t("trace.sqlLedger")}
                    <span className="chip tabular">{sql.length}</span>
                  </h3>
                </div>
                <SqlList entries={sql} />
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
