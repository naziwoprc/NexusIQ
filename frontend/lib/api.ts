/** Typed client for the NexusIQ FastAPI backend (JSON + Server-Sent Events). */
import type {
  AskBody,
  AskPayload,
  Health,
  HistoryMessage,
  Meta,
  Overview,
  RunDetail,
  RunList,
} from "./types";

export const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  constructor(message: string, status = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function detailFromBody(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const d = (body as { detail?: unknown }).detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) {
    const msgs = d
      .map((item) => (item && typeof item === "object" && "msg" in item ? String((item as { msg: unknown }).msg) : null))
      .filter(Boolean);
    return msgs.length ? msgs.join("; ") : null;
  }
  return null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { Accept: "application/json", ...(init?.headers || {}) },
    });
  } catch (err) {
    if ((err as Error)?.name === "AbortError") throw err;
    throw new ApiError(`Cannot reach the API at ${API_BASE}. Is the backend running?`, 0);
  }
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* ignore non-JSON errors */
    }
    throw new ApiError(detailFromBody(body) || `Request failed with status ${res.status}.`, res.status);
  }
  return (await res.json()) as T;
}

export function getHealth(): Promise<Health> {
  return request<Health>("/api/health");
}

export function getMeta(): Promise<Meta> {
  return request<Meta>("/api/meta");
}

export function getOverview(start?: string, end?: string): Promise<Overview> {
  const params = new URLSearchParams();
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  const qs = params.toString();
  return request<Overview>(`/api/overview${qs ? `?${qs}` : ""}`);
}

export function askCopilot(body: AskBody): Promise<AskPayload> {
  return request<AskPayload>("/api/copilot/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getTraceRuns(limit = 25, offset = 0): Promise<RunList> {
  return request<RunList>(`/api/trace/runs?limit=${limit}&offset=${offset}`);
}

export function getTraceRun(runId: string): Promise<RunDetail> {
  return request<RunDetail>(`/api/trace/runs/${encodeURIComponent(runId)}`);
}

/* ------------------------------------------------------------------ streaming */
export interface StreamHandlers {
  onOpen?: (data: { conversation_id?: string; mode?: string }) => void;
  onRoute?: (data: AskPayload["route"]) => void;
  onTrace?: (data: NonNullable<AskPayload["trace"]>[number]) => void;
  onSql?: (data: NonNullable<AskPayload["sql"]>[number]) => void;
  onAnswer?: (data: { answer: string; method?: string }) => void;
  onDone?: (data: AskPayload) => void;
  onError?: (data: { message?: string }) => void;
}

function dispatchSSE(block: string, handlers: StreamHandlers): void {
  let event = "message";
  const dataLines: string[] = [];
  for (const rawLine of block.replace(/\r\n/g, "\n").split("\n")) {
    if (!rawLine || rawLine.startsWith(":")) continue;
    if (rawLine.startsWith("event:")) event = rawLine.slice(6).trim();
    else if (rawLine.startsWith("data:")) dataLines.push(rawLine.slice(5).trimStart());
  }
  if (!dataLines.length) return;
  let data: unknown;
  try {
    data = JSON.parse(dataLines.join("\n"));
  } catch {
    return;
  }
  const payload = data as never;
  switch (event) {
    case "open":
      handlers.onOpen?.(payload);
      break;
    case "route":
      handlers.onRoute?.(payload);
      break;
    case "trace":
      handlers.onTrace?.(payload);
      break;
    case "sql":
      handlers.onSql?.(payload);
      break;
    case "answer":
      handlers.onAnswer?.(payload);
      break;
    case "done":
      handlers.onDone?.(payload);
      break;
    case "error":
      handlers.onError?.(payload);
      break;
    default:
      break;
  }
}

/**
 * POST the question and consume the Server-Sent Events stream.
 * Events: open, route, trace, sql, answer, done, error.
 */
export async function streamCopilot(
  body: AskBody,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/copilot/ask/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if ((err as Error)?.name === "AbortError") throw err;
    throw new ApiError(`Cannot reach the API at ${API_BASE}. Is the backend running?`, 0);
  }
  if (!res.ok) {
    let payload: unknown = null;
    try {
      payload = await res.json();
    } catch {
      /* ignore */
    }
    throw new ApiError(detailFromBody(payload) || `Request failed with status ${res.status}.`, res.status);
  }
  if (!res.body) {
    throw new ApiError("This browser does not support streaming responses.", 0);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      let idx = buffer.indexOf("\n\n");
      while (idx !== -1) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        dispatchSSE(block, handlers);
        idx = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode().replace(/\r\n/g, "\n");
    if (buffer.trim()) dispatchSSE(buffer, handlers);
  } finally {
    try {
      reader.releaseLock();
    } catch {
      /* ignore */
    }
  }
}

/** Build trimmed conversation history for follow-up questions. */
export function buildHistory(
  turns: Array<{ question: string; answer?: string; status: string }>,
  maxMessages = 12,
): HistoryMessage[] {
  const history: HistoryMessage[] = [];
  for (const turn of turns) {
    if (turn.status !== "done" || !turn.answer?.trim()) continue;
    history.push({ role: "user", content: turn.question.slice(0, 3800) });
    history.push({ role: "assistant", content: turn.answer.slice(0, 3800) });
  }
  return history.slice(-maxMessages);
}
