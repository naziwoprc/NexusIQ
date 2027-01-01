"use client";

import { BookOpen, Database } from "lucide-react";
import { StatusChip } from "@/components/ui";
import { useI18n } from "@/components/providers";
import { localize } from "@/lib/i18n";
import type { RetrievalInfo, SourceEntry } from "@/lib/types";

/** Structured policy excerpts cited by a policy or hybrid answer. */
export function SourceList({ sources }: { sources: SourceEntry[] }) {
  const { t } = useI18n();
  if (!sources.length) return null;
  return (
    <div>
      <p className="eyebrow mb-2 flex items-center gap-1.5">
        <BookOpen className="h-3.5 w-3.5" />
        {t("copilot.sources")} <span className="text-ink-faint">({sources.length})</span>
      </p>
      <ul className="space-y-2">
        {sources.map((src) => (
          <li
            key={`${src.index}-${src.chunk_id}`}
            className="rounded-xl border border-line bg-surface-2/35 p-3"
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="chip chip-strong tabular">[{src.index}]</span>
              <span className="font-mono ltr inline-block text-[10.5px] text-ink-faint">
                {src.chunk_id}
              </span>
              <span className="chip ms-auto">
                {src.lang} · v{src.version}
              </span>
            </div>
            <p className="mt-1.5 text-xs font-semibold leading-5 text-ink" dir="auto">
              {src.policy_title} › {src.section_title}
            </p>
            {src.quote && (
              <blockquote
                className="mt-1.5 border-s-2 border-primary/50 ps-2.5 text-[11.5px] leading-5 text-ink-soft"
                dir="auto"
              >
                «{src.quote}»
              </blockquote>
            )}
            <p className="mt-1 text-[10px] text-ink-faint" dir="auto">
              {src.source_path} · {src.effective_from}
            </p>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Retrieval summary for a policy/hybrid run: method, status and retrieved chunks. */
export function RetrievalPanel({ retrieval }: { retrieval: RetrievalInfo }) {
  const { locale, t } = useI18n();
  const hits = retrieval.hits ?? [];
  return (
    <div>
      <p className="eyebrow mb-2 flex items-center gap-1.5">
        <Database className="h-3.5 w-3.5" />
        {t("copilot.retrieval")}
      </p>
      <div className="flex flex-wrap items-center gap-1.5">
        <StatusChip status={retrieval.status} />
        <span className="chip">{localize(locale, retrieval.method)}</span>
        {typeof retrieval.k === "number" && (
          <span className="chip tabular">top-{retrieval.k}</span>
        )}
        {typeof retrieval.returned === "number" && (
          <span className="chip tabular">
            {retrieval.returned}
            {typeof retrieval.k === "number" ? `/${retrieval.k}` : ""} chunks
          </span>
        )}
      </div>
      {retrieval.model && (
        <p className="font-mono ltr mt-1.5 inline-block break-all text-[10px] text-ink-faint">
          {retrieval.model}
          {retrieval.revision ? `@${retrieval.revision.slice(0, 12)}` : ""}
        </p>
      )}
      {retrieval.error && (
        <p className="mt-1.5 text-[11px] leading-5 text-ink-soft" dir="auto">
          {retrieval.error}
        </p>
      )}
      {hits.length > 0 && (
        <ul className="mt-2 space-y-1">
          {hits.map((hit) => (
            <li
              key={`${hit.rank}-${hit.chunk_id}`}
              className="flex items-center justify-between gap-2 rounded-lg border border-line bg-surface-2/30 px-2 py-1.5 text-[10.5px]"
            >
              <span className="font-mono ltr inline-block min-w-0 truncate text-ink-soft">
                {hit.chunk_id}
              </span>
              <span className="tabular shrink-0 text-ink-faint">
                {hit.confidence.toFixed(3)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
