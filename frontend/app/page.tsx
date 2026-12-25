"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  ArrowRight,
  Coins,
  Database,
  Gauge,
  Receipt,
  RefreshCw,
  ShieldCheck,
  ShoppingCart,
  Sparkles,
  TrendingUp,
  TriangleAlert,
  Users,
  Wallet,
  Waypoints,
  type LucideIcon,
} from "lucide-react";
import { CategoryBars, TrendChart } from "@/components/charts";
import { useI18n } from "@/components/providers";
import { DeltaChip, ErrorBox, SectionHeading, Skeleton, TiltCard } from "@/components/ui";
import { getMeta, getOverview } from "@/lib/api";
import { cn, fmtDateRange, fmtMoney, fmtSignedPoints, fmtUnit } from "@/lib/format";
import { localize, localizeRange, type DictKey } from "@/lib/i18n";
import type { Meta, Overview, QuickDate } from "@/lib/types";

const KPI_META: Record<string, { icon: LucideIcon; key: DictKey }> = {
  net_revenue: { icon: Wallet, key: "overview.netRevenue" },
  gross_profit: { icon: TrendingUp, key: "overview.grossProfit" },
  completed_orders: { icon: ShoppingCart, key: "overview.orders" },
  active_customers: { icon: Users, key: "overview.customers" },
  aov: { icon: Receipt, key: "overview.aov" },
};

const SIGNAL_ICONS: Record<string, LucideIcon> = {
  conversion_rate: Gauge,
  cancellation_rate: TriangleAlert,
  refund_rate: Coins,
};

export default function OverviewPage() {
  const { locale, t } = useI18n();
  const [data, setData] = useState<Overview | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [selected, setSelected] = useState<{ label: string; start?: string; end?: string }>({
    label: "Last 90 days",
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (start?: string, end?: string) => {
    setLoading(true);
    setError(null);
    try {
      const res = await getOverview(start, end);
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    getMeta()
      .then(setMeta)
      .catch(() => {});
  }, [load]);

  function pickRange(q: QuickDate) {
    setSelected({ label: q.label, start: q.start, end: q.end });
    load(q.start, q.end);
  }

  function refresh() {
    load(selected.start, selected.end);
  }

  const mainQuestion =
    meta?.sample_questions?.[locale]?.[0] ??
    (locale === "fa" ? "چرا درآمد این ماه افت کرد؟" : "Why did revenue drop this month?");

  const granularityKey = `overview.granularity.${data?.period.granularity ?? "day"}` as DictKey;

  return (
    <div className="animate-rise space-y-6">
      {/* ---------------------------------------------------------- header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">{t("overview.eyebrow")}</p>
          <h1 className="mt-1 text-2xl font-extrabold tracking-tight text-ink sm:text-[30px]">
            {t("overview.title")}
          </h1>
          <p className="mt-1.5 max-w-xl text-[13px] leading-6 text-ink-soft">{t("overview.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {meta && (
            <span className="chip tabular ltr" title={t("common.dataWindow")}>
              <Database className="h-3 w-3" />
              {meta.data_window.start} → {meta.data_window.end}
            </span>
          )}
          <button
            type="button"
            className="btn-secondary !px-3 !py-2 text-xs"
            onClick={refresh}
            disabled={loading}
          >
            <RefreshCw className={cn("h-4 w-4", loading && "animate-spin-slow")} />
            {t("common.refresh")}
          </button>
        </div>
      </div>

      {error && !data && <ErrorBox message={error} onRetry={refresh} />}

      {!data && !error && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-36" />
            ))}
          </div>
          <div className="grid gap-4 xl:grid-cols-5">
            <Skeleton className="h-80 xl:col-span-3" />
            <Skeleton className="h-80 xl:col-span-2" />
          </div>
        </div>
      )}

      {data && (
        <>
          {/* ---------------------------------------------------- range pills */}
          <div className="flex flex-wrap items-center gap-2">
            {data.quick_dates.map((q) => {
              const active = q.label === selected.label;
              return (
                <button
                  key={q.label}
                  type="button"
                  onClick={() => pickRange(q)}
                  className={cn(
                    "cursor-pointer rounded-full border px-3.5 py-1.5 text-xs font-medium transition-all duration-200",
                    active
                      ? "border-transparent bg-primary text-primary-ink shadow-soft"
                      : "border-line bg-surface/60 text-ink-soft hover:-translate-y-0.5 hover:border-line-strong hover:text-ink",
                  )}
                >
                  {localizeRange(locale, q.label)}
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-ink-soft">
            <span>
              <span className="text-ink-faint">{t("overview.period")}: </span>
              <span className="tabular ltr inline-block font-medium text-ink">
                {localize(locale, fmtDateRange(data.period.start, data.period.end))}
              </span>{" "}
              <span className="text-ink-faint">
                ({data.period.days} {t("overview.daysUnit")} · {t(granularityKey)})
              </span>
            </span>
            <span>
              <span className="text-ink-faint">{t("overview.comparedWith")}: </span>
              <span className="tabular ltr inline-block">
                {localize(locale, fmtDateRange(data.previous_period.start, data.previous_period.end))}
              </span>
            </span>
          </div>

          {/* ---------------------------------------------------------- KPIs */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
            {data.kpis.map((k) => {
              const info = KPI_META[k.key];
              const Icon = info?.icon ?? Activity;
              return (
                <TiltCard key={k.key} className="card-elevated p-4 sm:p-5">
                  <div className="tilt-inner relative z-20">
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-primary/12 text-primary">
                        <Icon className="h-4 w-4" />
                      </span>
                      <DeltaChip value={k.delta_pct} good={k.good} />
                    </div>
                    <p className="mt-3 text-xs font-medium text-ink-soft">
                      {info ? t(info.key) : localize(locale, k.label)}
                    </p>
                    <p className="tabular ltr mt-1 text-[26px] font-extrabold leading-tight tracking-tight text-ink">
                      {k.display}
                    </p>
                    <p className="mt-1.5 text-[11px] text-ink-faint">
                      {t("common.vs")}{" "}
                      <span className="tabular ltr inline-block font-medium text-ink-soft">
                        {fmtUnit(k.previous, k.format)}
                      </span>
                    </p>
                  </div>
                </TiltCard>
              );
            })}
          </div>

          {/* ------------------------------------------------------- signals */}
          <section className="space-y-3">
            <SectionHeading
              eyebrow={t("overview.signalsTitle")}
              title={t("overview.signalsTitle")}
              subtitle={t("overview.signalsSubtitle")}
            />
            <div className="grid gap-4 sm:grid-cols-3">
              {data.signals.map((s) => {
                const Icon = SIGNAL_ICONS[s.key] ?? Activity;
                return (
                  <div key={s.key} className="card flex flex-col gap-2 p-4">
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-2 text-xs font-medium text-ink-soft">
                        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary/10 text-primary">
                          <Icon className="h-3.5 w-3.5" />
                        </span>
                        {localize(locale, s.key || s.label)}
                      </span>
                      <span className={cn("chip", s.worsened ? "chip-bad" : "chip-good")}>
                        {s.worsened ? t("overview.worsened") : t("overview.improved")}
                      </span>
                    </div>
                    <div className="flex items-baseline gap-2">
                      <span className="tabular ltr text-2xl font-extrabold tracking-tight text-ink">
                        {s.display}
                      </span>
                      <span className="tabular ltr text-[11px] text-ink-faint" dir="ltr">
                        {fmtSignedPoints(s.delta_pp)}
                      </span>
                    </div>
                    <p className="text-[11px] text-ink-faint">
                      {t("common.vs")}{" "}
                      <span className="tabular ltr inline-block">{s.previous_display}</span>
                    </p>
                  </div>
                );
              })}
            </div>
          </section>

          {/* -------------------------------------------------------- charts */}
          <div className="grid gap-4 xl:grid-cols-5">
            <div className="card flex flex-col p-4 sm:p-5 xl:col-span-3">
              <div className="mb-1 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="text-base font-bold tracking-tight text-ink">
                    {t("overview.trendTitle")}
                  </h3>
                  <p className="mt-0.5 text-xs text-ink-soft">{t("overview.trendSubtitle")}</p>
                </div>
                <div className="flex items-center gap-3 text-[11px] text-ink-soft">
                  <span className="flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-chart-1" />
                    {t("overview.netRevenue")}
                  </span>
                  <span className="flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-chart-2" />
                    {t("overview.grossRevenue")}
                  </span>
                </div>
              </div>
              <div className="min-h-[280px] flex-1">
                <TrendChart points={data.trend} />
              </div>
            </div>

            <div className="card p-4 sm:p-5 xl:col-span-2">
              <h3 className="text-base font-bold tracking-tight text-ink">
                {t("overview.categoriesTitle")}
              </h3>
              <p className="mt-0.5 text-xs text-ink-soft">{t("overview.categoriesSubtitle")}</p>
              <div className="mt-4">
                <CategoryBars categories={data.categories} />
              </div>
            </div>
          </div>

          {/* ------------------------------------------------ totals + CTA */}
          <div className="grid gap-4 lg:grid-cols-[1.1fr_1fr]">
            <div className="card p-4 sm:p-5">
              <h3 className="text-base font-bold tracking-tight text-ink">
                {t("overview.totalsTitle")}
              </h3>
              <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
                {[
                  { label: t("overview.grossRevenue"), value: data.totals.gross_revenue },
                  { label: t("overview.refunds"), value: data.totals.refunds },
                  { label: t("overview.netRevenue"), value: data.totals.net_revenue },
                  { label: t("overview.grossProfit"), value: data.totals.gross_profit },
                ].map((item) => (
                  <div key={item.label} className="rounded-xl border border-line bg-surface-2/40 p-3">
                    <p className="text-[11px] text-ink-faint">{item.label}</p>
                    <p className="tabular ltr mt-1 text-lg font-bold text-ink">
                      {fmtMoney(item.value, 0)}
                    </p>
                  </div>
                ))}
              </div>
              <p className="mt-3 flex items-center gap-1.5 text-[11px] text-ink-faint">
                <ShieldCheck className="h-3.5 w-3.5 text-primary" />
                {t("overview.comparedWith")}:{" "}
                <span className="tabular ltr inline-block">
                  {localize(locale, fmtDateRange(data.previous_period.start, data.previous_period.end))}
                </span>
              </p>
            </div>

            <div className="card-elevated relative overflow-hidden p-5 sm:p-6">
              <div className="aurora" aria-hidden>
                <span />
                <span />
                <span />
              </div>
              <div className="relative z-10">
                <p className="eyebrow flex items-center gap-1.5">
                  <Sparkles className="h-3.5 w-3.5 text-primary" />
                  NexusIQ Copilot
                </p>
                <h3 className="mt-2 text-lg font-extrabold leading-7 tracking-tight text-ink sm:text-xl">
                  {t("overview.ctaTitle")}
                </h3>
                <p className="mt-2 max-w-md text-[13px] leading-6 text-ink-soft">
                  {t("overview.ctaBody")}
                </p>
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <Link
                    href={`/copilot?q=${encodeURIComponent(mainQuestion)}`}
                    className="btn-primary"
                  >
                    <Sparkles className="h-4 w-4" />
                    {t("overview.ctaButton")}
                    <ArrowRight className="h-4 w-4 rtl:-scale-x-100" />
                  </Link>
                  <Link href="/trace" className="btn-secondary">
                    <Waypoints className="h-4 w-4" />
                    {t("overview.ctaSecondary")}
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
