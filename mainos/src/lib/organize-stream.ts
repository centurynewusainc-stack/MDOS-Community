import type { OrganizePlan } from "./api/client";

export type OrganizeStats = Record<string, number>;
export interface OrganizeProgress {
  type: "progress" | "heartbeat";
  stage?: string;
  step?: string;
  elapsed_seconds?: number;
  details?: {
    category?: string;
    labels?: string[];
    folder_name?: string;
    error_code?: string;
    reason?: string;
  };
  message?: string;
  documents?: { id: string; title: string }[];
  completed?: number;
  total?: number;
  outcome?: string;
  stats?: OrganizeStats;
}
export interface OrganizeResult {
  plan: OrganizePlan;
  stats: OrganizeStats;
}

export interface OrganizeActivity {
  current: OrganizeProgress | null;
  history: {
    document: { id: string; title: string };
    event: OrganizeProgress;
    receivedAt: number;
    startedAt: number;
    sequence: number;
  }[];
  historyCount: number;
  lastBusinessAt: number;
  lastHeartbeatAt: number | null;
}

export function createOrganizeActivity(now = Date.now()): OrganizeActivity {
  return {
    current: null,
    history: [],
    historyCount: 0,
    lastBusinessAt: now,
    lastHeartbeatAt: null,
  };
}

/** Heartbeats are transport liveness, never completed work or a new document. */
export function recordOrganizeProgress(
  state: OrganizeActivity,
  event: OrganizeProgress,
  now = Date.now(),
): OrganizeActivity {
  if (event.type === "heartbeat") return { ...state, lastHeartbeatAt: now };
  const { elapsed_seconds: _elapsed, ...businessEvent } = event;
  const { elapsed_seconds: _previousElapsed, ...previousBusinessEvent } = state.current ?? {};
  if (JSON.stringify(businessEvent) === JSON.stringify(previousBusinessEvent))
    return { ...state, current: event };
  const entries = (event.documents ?? []).map((document, index) => ({
    document,
    event,
    receivedAt: now,
    startedAt: state.history.find((entry) => entry.document.id === document.id)?.startedAt ?? now,
    sequence: state.historyCount + index + 1,
  }));
  return {
    ...state,
    current: event,
    history: [...state.history, ...entries].slice(-2000),
    historyCount: state.historyCount + entries.length,
    lastBusinessAt: now,
  };
}

export async function readOrganizeStream(
  response: Response,
  onProgress: (event: OrganizeProgress) => void,
): Promise<OrganizeResult> {
  if (!response.body) throw new Error("浏览器无法读取整理进度");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      if (buffer.length > 4_000_000) throw new Error("整理结果过大，请缩小范围后重试");
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      if (done && buffer.trim()) {
        lines.push(buffer);
        buffer = "";
      }
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.type === "error") throw new Error(event.message || "整理失败");
        if (event.type === "complete") {
          if (!Array.isArray(event.plan?.groups) || !Array.isArray(event.plan?.title_suggestions))
            throw new Error("整理结果不完整，请重新检查");
          return { plan: event.plan, stats: event.stats ?? {} };
        }
        if (event.type === "progress" || event.type === "heartbeat") onProgress(event);
      }
      if (done) throw new Error("整理连接中断；已完成的分类保留，请检查后重试");
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
