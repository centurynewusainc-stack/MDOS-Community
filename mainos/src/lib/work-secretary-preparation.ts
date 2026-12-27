import type { WorkSecretaryPreparation } from "./api/client.ts";

export type WorkSecretaryPreparationPresentation = {
  title: string;
  detail: string;
  tone: "progress" | "warning" | "success" | "danger";
  actionLabel: string | null;
  actionTarget: "/memories" | "/knowledge" | "/settings?section=api" | null;
};

export type WorkSecretaryPreparationFailurePresentation = {
  detail: string;
  canRetry: boolean;
  actionLabel: string;
};

export function presentWorkSecretaryPreparationFailure(
  failure: WorkSecretaryPreparation["failures"][number],
): WorkSecretaryPreparationFailurePresentation {
  if (failure.error_code === "analysis_input_too_large") {
    return {
      detail: "文档超过单次完整分析上限（32,000 个字符），请拆分文档后重新准备。",
      canRetry: false,
      actionLabel: "请拆分文档",
    };
  }
  if (failure.error_code === "memory_evidence_invalid") {
    return {
      detail: "AI 原文引用未通过验证，未保存，请重试。",
      canRetry: failure.retryable,
      actionLabel: failure.retryable ? "重试" : "已达重试上限",
    };
  }
  return {
    detail: failure.error_code,
    canRetry: failure.retryable,
    actionLabel: failure.retryable ? "重试" : "已达重试上限",
  };
}

export function presentWorkSecretaryPreparation(
  preparation: WorkSecretaryPreparation,
): WorkSecretaryPreparationPresentation {
  const indexWork = preparation.index_scheduled_count + preparation.index_active_count;
  const analysisWork = preparation.analysis_scheduled_count + preparation.analysis_active_count;

  if (preparation.stage === "indexing") {
    return {
      title: "正在建立文档索引",
      detail: `本轮有 ${indexWork} 份文档进入索引；完成后会继续生成可审核的记忆候选。`,
      tone: "progress",
      actionLabel: null,
      actionTarget: null,
    };
  }
  if (preparation.stage === "analysis") {
    return {
      title: "正在分析文档证据",
      detail: `本轮有 ${analysisWork} 份文档进入分析。AI 只生成候选，不会替你确认结论。`,
      tone: "progress",
      actionLabel: null,
      actionTarget: null,
    };
  }
  if (preparation.stage === "review_required") {
    return {
      title: "文档分析完成，等待你审核",
      detail: `已有 ${preparation.review_required_count} 条候选记忆需要确认；确认后才能进入每日建议。`,
      tone: "warning",
      actionLabel: "审核候选记忆",
      actionTarget: "/memories",
    };
  }
  if (preparation.stage === "failed") {
    const failed = preparation.index_failed_count + preparation.analysis_failed_count;
    const allFailuresRequireSplit =
      preparation.failures.length > 0 &&
      preparation.failures.every((failure) => failure.error_code === "analysis_input_too_large");
    if (allFailuresRequireSplit) {
      return {
        title: `有 ${failed} 份文档需要拆分后再分析`,
        detail: "文档超过单次完整分析上限（32,000 个字符）。请拆分文档后重新准备。",
        tone: "danger",
        actionLabel: "打开知识库",
        actionTarget: "/knowledge",
      };
    }
    return {
      title: `有 ${failed} 个处理项需要处理`,
      detail: "失败项已保留，不会丢失原文或自动无限重试。请查看错误后决定重试或修改来源。",
      tone: "danger",
      actionLabel: "查看处理状态",
      actionTarget: "/memories",
    };
  }
  if (preparation.stage === "blocked") {
    if (preparation.blockers.includes("no_documents")) {
      return {
        title: "还没有可准备的文档",
        detail: "先在知识库中创建文档，或在本地版连接一个文档文件夹。",
        tone: "warning",
        actionLabel: "打开知识库",
        actionTarget: "/knowledge",
      };
    }
    if (preparation.blockers.includes("no_confirmed_memory")) {
      return {
        title: "暂时没有可用于建议的确认记忆",
        detail:
          "本轮分析没有留下候选，或候选尚未确认。可补充包含项目、承诺、截止时间或风险的文档后再次准备。",
        tone: "warning",
        actionLabel: "打开知识库",
        actionTarget: "/knowledge",
      };
    }
    return {
      title: "AI 分析尚未启用",
      detail: "文档仍可本地索引；启用本地模型或 MDOS AI 套餐后，才能生成候选记忆。",
      tone: "warning",
      actionLabel: "打开 AI 设置",
      actionTarget: "/settings?section=api",
    };
  }
  return {
    title: "工作秘书素材已准备好",
    detail: `已确认 ${preparation.confirmed_memory_count} 条记忆，可以按当前证据生成今日建议。`,
    tone: "success",
    actionLabel: null,
    actionTarget: null,
  };
}
