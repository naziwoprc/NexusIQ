"use client";

import { useRef, useState, type MouseEvent, type ReactNode } from "react";
import {
  ArrowDownRight,
  ArrowUpRight,
  Check,
  ChevronDown,
  Code2,
  Copy,
  LoaderCircle,
  Minus,
  RefreshCw,
  TriangleAlert,
} from "lucide-react";
import { cn, fmtMs, fmtSignedPercent } from "@/lib/format";
import { localize } from "@/lib/i18n";
import type { SqlEntry } from "@/lib/types";
import { useI18n } from "./providers";

/* ------------------------------------------------------------------ 3D tilt card */
export function TiltCard({
  children,
  className,
  max = 7,
  glare = true,
}: {
  children: ReactNode;
  className?: string;
  max?: number;
  glare?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);

  function handleMove(e: MouseEvent<HTMLDivElement>) {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const px = (e.clientX - rect.left) / rect.width - 0.5;
    const py = (e.clientY - rect.top) / rect.height - 0.5;
    el.style.transform = `perspective(1000px) rotateX(${(-py * max).toFixed(2)}deg) rotateY(${(px * max).toFixed(2)}deg) translateZ(0)`;
    el.style.setProperty("--nx-mx", `${((px + 0.5) * 100).toFixed(1)}%`);
    el.style.setProperty("--nx-my", `${((py + 0.5) * 100).toFixed(1)}%`);
  }

  function handleLeave() {
    const el = ref.current;
    if (el) el.style.transform = "perspective(1000px) rotateX(0deg) rotateY(0deg) translateZ(0)";
  }

  return (
    <div
      ref={ref}
      onMouseMove={handleMove}
      onMouseLeave={handleLeave}
      className={cn("tilt group relative", className)}
    >
      {glare && (
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0 z-10 rounded-[inherit] opacity-0 transition-opacity duration-300 group-hover:opacity-100"
          style={{
            background:
              "radial-gradient(460px circle at var(--nx-mx, 50%) var(--nx-my, 50%), color-mix(in srgb, var(--nx-primary) 16%, transparent), transparent 62%)",
          }}
        />
      )}
      {children}
    </div>
  );
}

/* ------------------------------------------------------------------ small pieces */
export function Spinner({ className }: { className?: string }) {
  return <LoaderCircle className={cn("animate-spin-slow", className)} />;
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("skeleton", className)} />;
}

export function DeltaChip({
  value,
  good,
  label,
  className,
}: {
  value: number | null | undefined;
  good?: boolean | null;
  label?: string;
  className?: string;
}) {
  if (value === null || value === undefined) return null;
  const flat = Math.abs(value) < 0.005;
  const Icon = flat ? Minus : value > 0 ? ArrowUpRight : ArrowDownRight;
  const tone = good === true ? "chip-good" : good === false ? "chip-bad" : "";
  return (
    <span className={cn("chip tabular", tone, className)}>
      <Icon className="h-3.5 w-3.5" />
      <span className="ltr tabular">{label ?? fmtSignedPercent(value)}</span>
    </span>
  );
}

const GOOD_STATUS = new Set(["ok", "verified", "supported", "investigate", "analytics", "improved", "good"]);
const BAD_STATUS = new Set(["error", "refused", "mismatch", "not_supported", "worsened", "bad", "critical"]);
const WARN_STATUS = new Set([
  "warning",
  "needs_review",
  "partially_supported",
  "mismatch_fallback",
  "fallback",
  "skipped",
  "unmatched",
]);

export function StatusChip({
  status,
  label,
  className,
}: {
  status: string;
  label?: string;
  className?: string;
}) {
  const { locale } = useI18n();
  const key = (status || "").toLowerCase();
  const tone = GOOD_STATUS.has(key)
    ? "chip-good"
    : BAD_STATUS.has(key)
      ? "chip-bad"
      : WARN_STATUS.has(key)
        ? "chip-warn"
        : "";
  return (
    <span className={cn("chip", tone, className)}>
      <span
        className={cn(
          "h-1.5 w-1.5 rounded-full",
          GOOD_STATUS.has(key)
            ? "bg-good"
            : BAD_STATUS.has(key)
              ? "bg-bad"
              : WARN_STATUS.has(key)
                ? "bg-warn"
                : "bg-ink-faint",
        )}
      />
      {label ?? localize(locale, status)}
    </span>
  );
}

export function SectionHeading({
  eyebrow,
  title,
  subtitle,
  action,
  className,
}: {
  eyebrow?: string;
  title: string;
  subtitle?: string;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-end justify-between gap-4", className)}>
      <div className="min-w-0">
        {eyebrow && <p className="eyebrow mb-1.5">{eyebrow}</p>}
        <h2 className="text-lg font-bold tracking-tight text-ink sm:text-xl">{title}</h2>
        {subtitle && <p className="mt-1 max-w-2xl text-[13px] leading-6 text-ink-soft">{subtitle}</p>}
      </div>
      {action && <div className="flex flex-wrap items-center gap-2">{action}</div>}
    </div>
  );
}

export function CopyButton({ text, className }: { text: string; className?: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard unavailable */
    }
  }

  return (
    <button type="button" onClick={copy} className={cn("btn-ghost", className)} title={t("common.copy")}>
      {copied ? <Check className="h-3.5 w-3.5 text-good" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? t("common.copied") : t("common.copy")}
    </button>
  );
}

export function ErrorBox({
  message,
  onRetry,
  className,
}: {
  message: string;
  onRetry?: () => void;
  className?: string;
}) {
  const { t } = useI18n();
  return (
    <div className={cn("card flex flex-col items-center gap-3 p-8 text-center", className)}>
      <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-bad/10 text-bad">
        <TriangleAlert className="h-5 w-5" />
      </span>
      <p className="max-w-md text-sm leading-6 text-ink-soft">{message}</p>
      {onRetry && (
        <button type="button" className="btn-secondary" onClick={onRetry}>
          <RefreshCw className="h-4 w-4" />
          {t("common.retry")}
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  subtitle,
  className,
}: {
  icon?: ReactNode;
  title: string;
  subtitle?: string;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center gap-2 px-6 py-12 text-center", className)}>
      {icon && (
        <span className="mb-2 flex h-12 w-12 items-center justify-center rounded-2xl border border-line bg-surface-2/60 text-ink-soft">
          {icon}
        </span>
      )}
      <p className="text-sm font-semibold text-ink">{title}</p>
      {subtitle && <p className="max-w-sm text-xs leading-5 text-ink-soft">{subtitle}</p>}
    </div>
  );
}

export function SqlList({
  entries,
  className,
  initialOpen,
}: {
  entries: SqlEntry[];
  className?: string;
  initialOpen?: string | null;
}) {
  const { locale, t } = useI18n();
  const [open, setOpen] = useState<string | null>(initialOpen ?? null);

  if (!entries.length) {
    return <p className={cn("text-xs text-ink-faint", className)}>{t("trace.noSql")}</p>;
  }

  return (
    <div className={cn("space-y-2", className)}>
      {entries.map((entry) => {
        const isOpen = open === entry.id;
        return (
          <div key={entry.id} className="overflow-hidden rounded-xl border border-line bg-surface-2/40">
            <button
              type="button"
              onClick={() => setOpen(isOpen ? null : entry.id)}
              className="flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-start transition-colors hover:bg-surface-2/70"
            >
              <Code2 className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
              <span className="min-w-0 truncate text-xs font-medium text-ink" dir="auto">
                {entry.title || entry.id}
              </span>
              <span className="ms-auto flex shrink-0 items-center gap-2 text-[11px] text-ink-faint">
                {typeof entry.rows === "number" && (
                  <span className="tabular">
                    {entry.rows} {t("copilot.rows")}
                  </span>
                )}
                {typeof entry.duration_ms === "number" && entry.duration_ms > 0 && (
                  <span className="tabular">{fmtMs(entry.duration_ms)}</span>
                )}
                <span className={cn("h-1.5 w-1.5 rounded-full", entry.ok ? "bg-good" : "bg-bad")} />
                <ChevronDown className={cn("h-4 w-4 transition-transform", isOpen && "rotate-180")} />
              </span>
            </button>
            {isOpen && (
              <div className="border-t border-line px-3 pb-3 pt-2.5">
                {entry.error && <p className="mb-2 text-xs text-bad">{entry.error}</p>}
                <pre className="code-block max-h-80 overflow-auto">
                  <code>{entry.sql || "—"}</code>
                </pre>
                {entry.source && (
                  <p className="mt-2 text-[11px] text-ink-faint">
                    {localize(locale, entry.source)}
                  </p>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
