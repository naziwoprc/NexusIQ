/** Shared response types for the NexusIQ API (kept in sync with backend/app/api/schemas.py and agents). */

export type Language = "en" | "fa";
export type Mode = "offline" | "llm";
export type Method = "offline" | "llm" | "offline_fallback" | "refused" | "error" | string;
export type Unit = "currency" | "percent" | "number";
export type Intent = "investigate" | "analytics" | "policy" | "hybrid" | "refused" | string;
export type Severity = "critical" | "warning" | "info" | string;

export interface DataWindow {
  start: string;
  end: string;
}

export interface Meta {
  app: string;
  data_window: DataWindow;
  latest_month: string;
  previous_month: string;
  categories: string[];
  regions: string[];
  segments: string[];
  devices: string[];
  metric_definitions: Record<string, string>;
  sample_questions: Record<string, string[]>;
  llm_enabled: boolean;
  llm_model: string | null;
  mode: Mode;
}

export interface Health {
  status: string;
  app: string;
  database: boolean;
  llm_enabled: boolean;
  mode: Mode;
}

/* ------------------------------------------------------------------ overview */
export interface PeriodRange {
  start: string;
  end: string;
}

export interface OverviewPeriod extends PeriodRange {
  days: number;
  granularity: "day" | "week" | string;
}

export interface Kpi {
  key: string;
  label: string;
  value: number;
  previous: number;
  display: string;
  format: "currency" | "percent" | "number";
  delta_pct: number | null;
  direction: "up" | "down" | "flat" | string;
  higher_is_better: boolean;
  good: boolean | null;
}

export interface Signal {
  key: string;
  label: string;
  hint: string;
  value: number;
  previous: number;
  display: string;
  previous_display: string;
  delta_pp: number;
  delta_pct: number | null;
  better: "higher" | "lower" | string;
  worsened: boolean;
}

export interface AnomalyAlert {
  week_start: string;
  week_end: string;
  metric: "cancellation_rate" | "refund_rate" | "payment_failure_rate" | string;
  value: number;
  baseline_mean: number;
  baseline_std: number;
  baseline_weeks: number;
  z_score: number;
  delta_pp: number;
  severity: "critical" | "warning" | string;
  kind: "single_week" | "sustained" | string;
  sustained: boolean;
}

export interface ImmatureWeek {
  week_start: string;
  week_end: string;
  reason: "refund_maturity" | "partial_week" | string;
}

export interface CategoryRow {
  category: string;
  net_revenue: number;
  gross_revenue: number;
  refunds: number;
  share_pct: number;
  change_pct: number | null;
  previous_net_revenue: number;
}

export interface TrendPoint {
  bucket: string;
  label: string;
  net_revenue: number;
  gross_revenue: number;
  refunds: number;
  orders: number;
}

export interface QuickDate {
  label: string;
  start: string;
  end: string;
}

export interface Overview {
  period: OverviewPeriod;
  previous_period: PeriodRange;
  kpis: Kpi[];
  signals: Signal[];
  alerts: AnomalyAlert[];
  immature_weeks: ImmatureWeek[];
  trend: TrendPoint[];
  categories: CategoryRow[];
  data_window: DataWindow;
  totals: { gross_revenue: number; refunds: number; net_revenue: number; gross_profit: number };
  quick_dates: QuickDate[];
  mode: Mode;
}

/* ------------------------------------------------------------------ copilot */
export interface ChartSeries {
  key: string;
  label: string;
}

export type ChartDatum = Record<string, string | number | null | undefined>;

export interface ChartSpec {
  id: string;
  title: string;
  type: "line" | "bar" | "comparison" | string;
  unit: Unit | string;
  x_key: string;
  data: ChartDatum[];
  series: ChartSeries[];
}

export interface Refusal {
  code: string;
  title: string;
  message: string;
  next_steps?: string[];
  suggestions?: string[];
}

export interface Finding {
  id: string;
  severity: Severity;
  title: string;
  detail: string;
}

export interface Hypothesis {
  key: string;
  label: string;
  status: "supported" | "partially_supported" | "not_supported" | string;
  confidence: number;
  evidence: string;
}

export interface RouteInfo {
  intent: Intent;
  focus: string;
  method: string;
  reason: string;
  confidence: number;
  refusal_code: string | null;
  language: string;
}

export interface TraceStep {
  agent: string;
  step: string;
  status: string;
  title: string;
  detail: string;
  duration_ms: number;
  meta?: Record<string, unknown>;
}

export interface SqlEntry {
  id: string;
  title: string;
  sql: string;
  ok: boolean;
  duration_ms?: number;
  rows?: number;
  source?: string;
  error?: string | null;
}

export interface Verification {
  status: "verified" | "mismatch" | "needs_review" | "mismatch_fallback" | "not_applicable" | string;
  checked?: number;
  unverified?: string[];
  unverified_count?: number;
  notes?: string[];
  source?: string;
  draft_unverified?: string[];
  /** Policy/hybrid source check: provenance only, judged separately from answerability. */
  source_check_only?: boolean;
  cited_chunk_ids?: string[];
  cited_indices?: number[];
  invalid_citations?: number[];
  missing_citations?: boolean;
  quote_mismatches?: string[];
  sources_checked?: number;
  /** Policy/hybrid answerability outcome (separate from the source check). */
  answerable?: boolean;
  abstain_reason?: string;
}

export interface SourceEntry {
  index: number;
  chunk_id: string;
  policy_key: string;
  policy_title: string;
  section_id: string;
  section_title: string;
  lang: string;
  version: string;
  effective_from: string;
  synthetic: boolean;
  source_path: string;
  quote: string;
  score?: number | null;
  confidence?: number | null;
}

export interface RetrievalHit {
  index: number;
  rank: number;
  chunk_id: string;
  policy_key: string;
  section_id: string;
  lang: string;
  score: number;
  confidence: number;
}

export interface RetrievalInfo {
  status: "ok" | "no_relevant_chunks" | "unavailable" | "error" | string;
  method: string;
  query?: string;
  k?: number;
  model?: string;
  revision?: string;
  hits?: RetrievalHit[];
  returned?: number;
  raw_hits?: number;
  min_chunk_score?: number;
  hybrid_template?: string;
  note?: string;
  error?: string;
}

export interface Metrics {
  latency_ms: number;
  tokens_in: number;
  tokens_out: number;
  tokens: number;
  cost_usd: number;
  llm_calls: number;
  sql_count: number;
  checks_run: number;
  checks_failed: number;
  llm_fallback: boolean;
}

export interface PeriodInfo {
  label: string;
  start: string;
  end: string;
  key?: string;
  kind?: string;
}

export type QueryRow = Record<string, unknown>;

export interface QueryData {
  title: string;
  mode: "value" | "comparison" | "comparison_grouped" | "ranking" | "grouped" | "llm" | "unmatched" | string;
  unit: Unit | string;
  metric: string;
  metric_label: string;
  columns: string[];
  rows: QueryRow[];
  row_count: number;
  truncated: boolean;
  duration_ms: number;
  group?: string | null;
  period: PeriodInfo | null;
  comparison: PeriodInfo | null;
}

export interface AskPayload {
  run_id: string;
  conversation_id: string;
  question: string;
  language: string;
  intent: Intent;
  focus: string;
  status: "ok" | "refused" | "error" | string;
  route: RouteInfo | null;
  answer: string;
  method: Method;
  refusal: Refusal | null;
  period: PeriodInfo | null;
  comparison: PeriodInfo | null;
  query: QueryData | null;
  charts: ChartSpec[];
  findings: Finding[];
  hypotheses: Hypothesis[];
  next_steps: string[];
  scenarios: string[];
  trace: TraceStep[];
  sql: SqlEntry[];
  /** Cited policy excerpts (policy and hybrid routes). */
  sources: SourceEntry[];
  /** Policy retrieval summary (policy and hybrid routes). */
  retrieval: RetrievalInfo | null;
  verification: Verification;
  metrics: Metrics;
  suggestions: string[];
  created_at: string;
  persisted?: boolean;
}

export interface HistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface AskBody {
  question: string;
  conversation_id?: string | null;
  history?: HistoryMessage[];
}

/* ------------------------------------------------------------------ trace */
export interface RunSummary {
  run_id: string;
  conversation_id: string;
  question: string;
  intent: string | null;
  focus: string | null;
  status: string;
  mode: string;
  model: string | null;
  duration_ms: number;
  tokens: number;
  cost_usd: number;
  sql_count: number;
  created_at: string;
}

export interface RunList {
  runs: RunSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface RunDetail {
  run: RunSummary;
  trace: Partial<AskPayload> & { answer?: string; trace?: TraceStep[]; sql?: SqlEntry[] };
}
