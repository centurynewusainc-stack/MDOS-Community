import type { Memory, MemoryEvidence, MemoryPipelineStatus } from "../lib/api/client";

export interface MemoryPipelineEmptyState {
  code: string;
  title: string;
  description: string;
  action: string | null;
}

export function memoryEmptyState(status: MemoryPipelineStatus): MemoryPipelineEmptyState {
  if (status.index_failed_count > 0) {
    return {
      code: "index_failed",
      title: "有文档索引失败",
      description: "正文已保留，可回到知识库重试索引。",
      action: "retry_indexing",
    };
  }
  if (status.parse_failed_count > 0) {
    return {
      code: "parse_failed",
      title: "有文件解析失败",
      description: "原文件仍然保留，可在知识库查看失败原因并重试。",
      action: "retry_parsing",
    };
  }
  if (status.analysis_failed_count > 0) {
    return {
      code: "analysis_failed",
      title: "有内容分析失败",
      description: "检查 AI 能力后重新触发分析。",
      action: "retry_analysis",
    };
  }
  const views: Record<string, MemoryPipelineEmptyState> = {
    no_source: {
      code: "no_source",
      title: "还没有可分析的内容源",
      description: "先添加文档，或连接邮件、日历来源。",
      action: "connect_source",
    },
    ai_disabled: {
      code: "ai_disabled",
      title: "AI 已禁用",
      description: "已有内容不会丢失；启用 AI 后才能提取候选记忆。",
      action: "open_ai_settings",
    },
    parse_pending: {
      code: "parse_pending",
      title: "正在解析内容",
      description: "解析完成后会继续索引。",
      action: null,
    },
    index_pending: {
      code: "index_pending",
      title: "正在建立索引",
      description: "索引完成后才能进行可靠分析。",
      action: null,
    },
    analysis_pending: {
      code: "analysis_pending",
      title: "等待 AI 分析",
      description: "系统正在从当前内容提取候选记忆。",
      action: null,
    },
    candidate_review: {
      code: "candidate_review",
      title: "候选记忆等待确认",
      description: "确认后才会进入正式连续记忆。",
      action: "review_candidates",
    },
  };
  return (
    views[status.blocking_reason ?? ""] ?? {
      code: "ready",
      title: "连续记忆链路正常",
      description: "当前没有待处理的候选记忆。",
      action: null,
    }
  );
}

export function memoryCanConfirm(memory: Memory): boolean {
  return memory.can_confirm && memory.evidence.some((evidence) => evidence.is_current);
}

export function selectableCandidateIds(memories: Memory[]): string[] {
  return memories.filter(memoryCanConfirm).map((memory) => memory.id);
}

export function evidenceDocumentTarget(evidence: MemoryEvidence): string | null {
  const expected = `/knowledge?document=${encodeURIComponent(evidence.document_id)}`;
  return evidence.open_target === expected ? expected : null;
}

export async function runCandidateActionAndRefresh<T>(
  action: () => Promise<T>,
  refresh: () => Promise<void>,
): Promise<T> {
  const result = await action();
  await refresh();
  return result;
}
