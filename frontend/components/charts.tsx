"use client";

import { useId, useMemo } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { cn, fmtAxis, fmtMoney, fmtPercent, fmtUnit } from "@/lib/format";
import { localize } from "@/lib/i18n";
import type { CategoryRow, ChartSpec, TrendPoint } from "@/lib/types";
import { useI18n } from "./providers";
import { DeltaChip } from "./ui";

const SERIES_COLORS = [
  "var(--nx-chart-1)",
  "var(--nx-chart-2)",
  "var(--nx-chart-3)",
  "var(--nx-chart-4)",
];

interface TooltipItem {
  name?: string | number;
  value?: number | string;
  color?: string;
  dataKey?: string | number;
}

interface TooltipProps {
  active?: boolean;
  payload?: TooltipItem[];
  label?: string | number;
}

function ChartTooltip({ active, payload, label, unit }: TooltipProps & { unit: string }) {
  if (!active || !payload || !payload.length) return null;
  return (
    <div
      dir="auto"
      className="rounded-xl border border-line bg-surface px-3 py-2 text-xs"
      style={{ boxShadow: "var(--nx-shadow)" }}
    >
      {label !== undefined && label !== null && (
        <p className="mb-1.5 font-semibold text-ink">{String(label)}</p>
      )}
      <div className="space-y-1">
        {payload.map((item, i) => (
          <div key={i} className="flex items-center gap-2">
            <span
              className="h-2 w-2 shrink-0 rounded-full"
              style={{ background: item.color || "var(--nx-chart-1)" }}
            />
            <span className="text-ink-soft">{String(item.name ?? item.dataKey ?? "")}</span>
            <span className="tabular ms-auto ps-4 font-semibold text-ink">
              {fmtUnit(item.value, unit)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

interface TickProps {
  x?: number;
  y?: number;
  payload?: { value?: string | number };
}

/** Two-line x-axis tick for short bar charts with long category names. */
function WrappedTick({ x, y, payload }: TickProps) {
  const text = String(payload?.value ?? "");
  const words = text.split(" ");
  const lines: string[] = [];
  let cur = "";
  for (const w of words) {
    const next = cur ? `${cur} ${w}` : w;
    if (next.length > 13 && cur) {
      lines.push(cur);
      cur = w;
    } else {
      cur = next;
    }
  }
  if (cur) lines.push(cur);
  return (
    <g transform={`translate(${x ?? 0},${y ?? 0})`}>
      {lines.slice(0, 2).map((ln, i) => (
        <text
          key={i}
          x={0}
          y={0}
          dy={i === 0 ? 12 : 24}
          textAnchor="middle"
          fill="var(--nx-ink-faint)"
          fontSize={10.5}
        >
          {ln}
        </text>
      ))}
    </g>
  );
}

/* ------------------------------------------------------------------ copilot chart card */
export function ChartCard({ spec, className }: { spec: ChartSpec; className?: string }) {
  const { locale } = useI18n();
  const isRtl = locale === "fa";
  const uid = useId().replace(/:/g, "");
  const isLine = spec.type === "line";

  const data = useMemo(
    () =>
      spec.data.map((row) => {
        const out: Record<string, unknown> = { ...row };
        const xv = row[spec.x_key];
        if (typeof xv === "string") out[spec.x_key] = localize(locale, xv);
        return out;
      }),
    [spec, locale],
  );

  const series = spec.series.map((s, i) => ({
    ...s,
    label: localize(locale, s.label),
    color: SERIES_COLORS[i % SERIES_COLORS.length],
  }));

  // Many categories -> horizontal bars so category names stay readable.
  const horizontal = !isLine && data.length > 3;
  const chartHeight = horizontal
    ? Math.min(340, Math.max(232, data.length * (series.length > 1 ? 46 : 36) + 36))
    : 228;

  return (
    <div className={cn("card overflow-hidden p-4", className)}>
      <div className="mb-1 flex items-start justify-between gap-2">
        <h4 className="text-[13px] font-semibold leading-6 text-ink" dir="auto">
          {localize(locale, spec.title)}
        </h4>
      </div>
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        {series.map((s) => (
          <span key={s.key} className="flex items-center gap-1.5 text-[11px] text-ink-soft">
            <span className="h-2 w-2 rounded-full" style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
      </div>
      <div style={{ height: chartHeight, direction: "ltr" }}>
        <ResponsiveContainer width="100%" height="100%">
          {isLine ? (
            <AreaChart data={data} margin={{ top: 6, right: 6, left: 0, bottom: 0 }}>
              <defs>
                {series.map((s, i) => (
                  <linearGradient key={s.key} id={`${uid}-${i}`} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={s.color} stopOpacity={0.32} />
                    <stop offset="100%" stopColor={s.color} stopOpacity={0.02} />
                  </linearGradient>
                ))}
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--nx-line)" vertical={false} />
              <XAxis
                dataKey={spec.x_key}
                reversed={isRtl}
                tickLine={false}
                axisLine={false}
                tick={{ fill: "var(--nx-ink-faint)", fontSize: 11 }}
                interval="preserveStartEnd"
                tickMargin={8}
              />
              <YAxis
                orientation={isRtl ? "right" : "left"}
                tickFormatter={(v) => fmtAxis(v, spec.unit)}
                tickLine={false}
                axisLine={false}
                tick={{ fill: "var(--nx-ink-faint)", fontSize: 11 }}
                width={52}
              />
              <Tooltip
                content={(props) => (
                  <ChartTooltip {...(props as unknown as TooltipProps)} unit={spec.unit} />
                )}
                cursor={{ stroke: "var(--nx-line-strong)", strokeDasharray: "4 4" }}
              />
              {series.map((s, i) => (
                <Area
                  key={s.key}
                  type="monotone"
                  dataKey={s.key}
                  name={s.label}
                  stroke={s.color}
                  strokeWidth={i === 0 ? 2.4 : 1.8}
                  strokeDasharray={i === 0 ? undefined : "5 4"}
                  fill={i === 0 ? `url(#${uid}-${i})` : "transparent"}
                  dot={false}
                  activeDot={{ r: 4, strokeWidth: 0 }}
                />
              ))}
            </AreaChart>
          ) : horizontal ? (
            <BarChart
              data={data}
              layout="vertical"
              margin={{ top: 4, right: 12, left: 4, bottom: 0 }}
              barGap={2}
            >
              <CartesianGrid strokeDasharray="3 3" stroke="var(--nx-line)" horizontal={false} />
              <XAxis
                type="number"
                reversed={isRtl}
                tickFormatter={(v) => fmtAxis(v, spec.unit)}
                tickLine={false}
                axisLine={false}
                tick={{ fill: "var(--nx-ink-faint)", fontSize: 11 }}
              />
              <YAxis
                type="category"
                dataKey={spec.x_key}
                orientation={isRtl ? "right" : "left"}
                tickLine={false}
                axisLine={false}
                tick={{ fill: "var(--nx-ink-soft)", fontSize: 11 }}
                width={108}
                tickFormatter={(v) =>
                  String(v).length > 15 ? `${String(v).slice(0, 14)}…` : String(v)
                }
              />
              <Tooltip
                content={(props) => (
                  <ChartTooltip {...(props as unknown as TooltipProps)} unit={spec.unit} />
                )}
                cursor={{ fill: "var(--nx-line)" }}
              />
              {series.map((s) => (
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  fill={s.color}
                  radius={isRtl ? [6, 0, 0, 6] : [0, 6, 6, 0]}
                  maxBarSize={18}
                />
              ))}
            </BarChart>
          ) : (
            <BarChart data={data} margin={{ top: 6, right: 6, left: 0, bottom: 16 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--nx-line)" vertical={false} />
              <XAxis
                dataKey={spec.x_key}
                reversed={isRtl}
                tickLine={false}
                axisLine={false}
                interval={0}
                tickMargin={6}
                tick={(props) => <WrappedTick {...(props as unknown as TickProps)} />}
              />
              <YAxis
                orientation={isRtl ? "right" : "left"}
                tickFormatter={(v) => fmtAxis(v, spec.unit)}
                tickLine={false}
                axisLine={false}
                tick={{ fill: "var(--nx-ink-faint)", fontSize: 11 }}
                width={52}
              />
              <Tooltip
                content={(props) => (
                  <ChartTooltip {...(props as unknown as TooltipProps)} unit={spec.unit} />
                )}
                cursor={{ fill: "var(--nx-line)" }}
              />
              {series.map((s, i) => (
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  fill={s.color}
                  radius={[6, 6, 0, 0]}
                  maxBarSize={42}
                />
              ))}
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ overview trend */
function TrendTooltip({
  active,
  payload,
  label,
}: TooltipProps) {
  const { locale, t } = useI18n();
  if (!active || !payload || !payload.length) return null;
  const row = (payload[0] as TooltipItem & { payload?: Record<string, unknown> }).payload ?? {};
  const rows: Array<{ key: string; label: string; value: string; color: string }> = [
    {
      key: "net_revenue",
      label: t("overview.netRevenue"),
      value: fmtUnit(row.net_revenue, "currency"),
      color: "var(--nx-chart-1)",
    },
    {
      key: "gross_revenue",
      label: t("overview.grossRevenue"),
      value: fmtUnit(row.gross_revenue, "currency"),
      color: "var(--nx-chart-2)",
    },
    {
      key: "refunds",
      label: t("overview.refunds"),
      value: fmtUnit(row.refunds, "currency"),
      color: "var(--nx-chart-3)",
    },
    {
      key: "orders",
      label: t("overview.orders"),
      value: fmtUnit(row.orders, "number"),
      color: "var(--nx-chart-4)",
    },
  ];
  return (
    <div
      dir="auto"
      className="rounded-xl border border-line bg-surface px-3 py-2 text-xs"
      style={{ boxShadow: "var(--nx-shadow)" }}
    >
      <p className="mb-1.5 font-semibold text-ink">{localize(locale, String(label ?? ""))}</p>
      <div className="space-y-1">
        {rows.map((r) => (
          <div key={r.key} className="flex items-center gap-2">
            <span className="h-2 w-2 rounded-full" style={{ background: r.color }} />
            <span className="text-ink-soft">{r.label}</span>
            <span className="tabular ms-auto ps-4 font-semibold text-ink">{r.value}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function TrendChart({ points, className }: { points: TrendPoint[]; className?: string }) {
  const { locale } = useI18n();
  const isRtl = locale === "fa";
  const uid = useId().replace(/:/g, "");
  const data = useMemo(
    () => points.map((p) => ({ ...p, label: localize(locale, p.label) })),
    [points, locale],
  );

  return (
    <div className={cn("h-full min-h-[280px] w-full", className)} style={{ direction: "ltr" }}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 10, right: 8, left: 0, bottom: 0 }}>
          <defs>
            <linearGradient id={`${uid}-net`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--nx-chart-1)" stopOpacity={0.35} />
              <stop offset="100%" stopColor="var(--nx-chart-1)" stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--nx-line)" vertical={false} />
          <XAxis
            dataKey="label"
            reversed={isRtl}
            tickLine={false}
            axisLine={false}
            tick={{ fill: "var(--nx-ink-faint)", fontSize: 11 }}
            interval="preserveStartEnd"
            tickMargin={8}
            minTickGap={24}
          />
          <YAxis
            orientation={isRtl ? "right" : "left"}
            tickFormatter={(v) => fmtAxis(v, "currency")}
            tickLine={false}
            axisLine={false}
            tick={{ fill: "var(--nx-ink-faint)", fontSize: 11 }}
            width={52}
          />
          <Tooltip
            content={(props) => (
              <TrendTooltip {...(props as unknown as TooltipProps)} />
            )}
            cursor={{ stroke: "var(--nx-line-strong)", strokeDasharray: "4 4" }}
          />
          <Area
            type="monotone"
            dataKey="net_revenue"
            name={localize(locale, "net revenue")}
            stroke="var(--nx-chart-1)"
            strokeWidth={2.4}
            fill={`url(#${uid}-net)`}
            dot={false}
            activeDot={{ r: 4, strokeWidth: 0 }}
          />
          <Area
            type="monotone"
            dataKey="gross_revenue"
            name={localize(locale, "gross revenue")}
            stroke="var(--nx-chart-2)"
            strokeWidth={1.7}
            strokeDasharray="5 4"
            fill="transparent"
            dot={false}
            activeDot={{ r: 3.5, strokeWidth: 0 }}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

/* ------------------------------------------------------------------ overview category mix */
export function CategoryBars({ categories }: { categories: CategoryRow[] }) {
  const { locale, t } = useI18n();
  const maxShare = Math.max(...categories.map((c) => c.share_pct), 1);

  return (
    <ul className="space-y-4">
      {categories.map((c, idx) => {
        const color = `var(--nx-chart-${(idx % 4) + 1})`;
        return (
          <li key={c.category}>
            <div className="mb-1.5 flex items-center justify-between gap-3">
              <span className="flex min-w-0 items-center gap-2 text-[13px] font-medium text-ink">
                <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: color }} />
                <span className="truncate">{localize(locale, c.category)}</span>
              </span>
              <span className="flex shrink-0 items-center gap-2 text-xs">
                <span className="tabular ltr inline-block text-ink-soft">{fmtMoney(c.net_revenue, 0)}</span>
                <DeltaChip value={c.change_pct} good={c.change_pct === null ? null : c.change_pct >= 0} />
              </span>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-surface-2">
              <div
                className="h-full rounded-full transition-all duration-700"
                style={{
                  width: `${Math.max(4, (c.share_pct / maxShare) * 100)}%`,
                  background: `linear-gradient(90deg, ${color}, color-mix(in srgb, ${color} 55%, transparent))`,
                }}
              />
            </div>
            <div className="mt-1 flex items-center justify-between text-[11px] text-ink-faint">
              <span className="tabular">
                {fmtPercent(c.share_pct, 1)} {t("overview.share")}
              </span>
              <span className="tabular">
                {t("overview.refunds")}:{" "}
                <span className="ltr inline-block">{fmtMoney(c.refunds, 0)}</span>
              </span>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
