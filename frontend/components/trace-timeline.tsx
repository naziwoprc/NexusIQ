"use client";

import { cn, fmtMs } from "@/lib/format";
import { localize } from "@/lib/i18n";
import type { TraceStep } from "@/lib/types";
import { useI18n } from "./providers";

function dotClass(status: string): string {
  const s = (status || "").toLowerCase();
  if (s === "ok") return "bg-good";
  if (s === "error") return "bg-bad";
  if (s === "refused") return "bg-warn";
  return "bg-warn/80";
}

export function TraceTimeline({
  steps,
  compact = false,
  className,
}: {
  steps: TraceStep[];
  compact?: boolean;
  className?: string;
}) {
  const { locale } = useI18n();
  if (!steps.length) return null;

  return (
    <ol className={cn("relative space-y-3 ps-4", className)}>
      <span className="absolute inset-y-1.5 start-[3px] w-px bg-line" aria-hidden />
      {steps.map((s, i) => (
        <li key={`${s.agent}-${s.step}-${i}`} className="relative">
          <span
            className={cn(
              "absolute -start-4 top-1.5 h-2 w-2 rounded-full ring-[3px] ring-surface",
              dotClass(s.status),
            )}
            aria-hidden
          />
          <div className="flex items-start justify-between gap-2">
            <p className="min-w-0 text-xs font-medium leading-5 text-ink" dir="auto">
              {s.title}
            </p>
            <span className="tabular shrink-0 text-[10px] leading-5 text-ink-faint">
              {s.duration_ms > 0 ? fmtMs(s.duration_ms) : ""}
            </span>
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
            <span className="chip !px-1.5 !py-0 text-[10px]">{localize(locale, s.agent)}</span>
            <span className="font-mono text-[10px] text-ink-faint" dir="ltr">
              {s.step}
            </span>
            {s.status && s.status !== "ok" && (
              <span className="text-[10px] text-warn" dir="auto">
                {localize(locale, s.status)}
              </span>
            )}
          </div>
          {s.detail && (
            <p
              className={cn(
                "mt-0.5 text-[11px] leading-5 text-ink-soft",
                compact && "line-clamp-2 text-ink-faint",
              )}
              dir="auto"
            >
              {s.detail}
            </p>
          )}
        </li>
      ))}
    </ol>
  );
}
