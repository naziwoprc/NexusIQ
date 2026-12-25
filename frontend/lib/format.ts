/** Formatting helpers shared by the Overview, Copilot and Trace pages. */

export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

const money2 = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const money0 = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

const numberFmt = new Intl.NumberFormat("en-US");

function toNumber(value: unknown): number {
  if (typeof value === "number") return Number.isFinite(value) ? value : 0;
  if (value === null || value === undefined || value === "") return 0;
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

export function fmtMoney(value: unknown, decimals: 0 | 2 = 2): string {
  const n = toNumber(value);
  return decimals === 0 ? money0.format(n) : money2.format(n);
}

export function fmtSignedMoney(value: unknown): string {
  const n = toNumber(value);
  const sign = n > 0 ? "+" : n < 0 ? "-" : "";
  return `${sign}${money2.format(Math.abs(n))}`;
}

export function fmtPercent(value: unknown, digits = 2): string {
  return `${toNumber(value).toFixed(digits)}%`;
}

export function fmtSignedPercent(value: unknown, digits = 1): string {
  const n = toNumber(value);
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(digits)}%`;
}

export function fmtSignedPoints(value: unknown, digits = 2): string {
  const n = toNumber(value);
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(digits)} pp`;
}

export function fmtNumber(value: unknown, decimals?: number): string {
  const n = toNumber(value);
  if (decimals !== undefined) {
    return new Intl.NumberFormat("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    }).format(n);
  }
  return Number.isInteger(n) ? numberFmt.format(n) : numberFmt.format(Number(n.toFixed(2)));
}

/** Compact formatting for chart axes: $1.2M, $320k, 4.5k. */
export function fmtCompact(value: unknown, unit = "number"): string {
  const n = toNumber(value);
  const abs = Math.abs(n);
  let core: string;
  if (abs >= 1_000_000_000) core = `${trimZero(n / 1_000_000_000)}B`;
  else if (abs >= 1_000_000) core = `${trimZero(n / 1_000_000)}M`;
  else if (abs >= 1_000) core = `${trimZero(n / 1_000)}k`;
  else core = trimZero(n);
  return unit === "currency" ? `$${core}` : core;
}

function trimZero(n: number): string {
  const rounded = Math.round(n * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}

/** Full-precision value with its unit, for tooltips and tables. */
export function fmtUnit(value: unknown, unit: string): string {
  const n = toNumber(value);
  if (unit === "currency") {
    return fmtMoney(n, Number.isInteger(n) ? 0 : 2);
  }
  if (unit === "percent") {
    return `${n.toFixed(2)}%`;
  }
  return fmtNumber(n);
}

export function fmtAxis(value: unknown, unit: string): string {
  if (unit === "currency") return fmtCompact(value, "currency");
  if (unit === "percent") return `${trimZero(toNumber(value))}%`;
  return fmtCompact(value, "number");
}

export function fmtMs(value: unknown): string {
  const n = toNumber(value);
  if (n >= 1000) return `${(n / 1000).toFixed(2)} s`;
  if (n >= 100) return `${Math.round(n)} ms`;
  if (n >= 1) return `${n.toFixed(1)} ms`;
  return `${n.toFixed(2)} ms`;
}

export function fmtUsd(value: unknown): string {
  const n = toNumber(value);
  if (n === 0) return "$0.00";
  if (n < 0.01) return `$${n.toFixed(6)}`;
  return `$${n.toFixed(4)}`;
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function humanize(value: string | null | undefined): string {
  if (!value) return "";
  const spaced = value.replace(/[_-]+/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function fmtDateRange(start: string, end: string): string {
  const s = new Date(`${start}T00:00:00Z`);
  const e = new Date(`${end}T00:00:00Z`);
  if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) return `${start} → ${end}`;
  const f = (d: Date) => d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  return `${f(s)} → ${f(e)}`;
}

/** Value for a raw query row cell, applying the query unit to numbers. */
export function fmtQueryValue(value: unknown, unit: string): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return fmtUnit(value, unit);
  return String(value);
}
