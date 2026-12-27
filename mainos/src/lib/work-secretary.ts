import type {
  WorkSecretaryAction,
  WorkSecretaryActionGroup,
  WorkSecretaryDashboard,
} from "./api/client.ts";

export const secretaryActionGroups: WorkSecretaryActionGroup[] = [
  "top_priorities",
  "decisions",
  "commitments",
  "waiting_replies",
  "stalled_projects",
  "risks",
  "opportunities",
  "meeting_preparation",
  "information_changes",
];

export function groupSecretaryActions(actions: WorkSecretaryAction[]) {
  const groups = Object.fromEntries(
    secretaryActionGroups.map((group) => [group, [] as WorkSecretaryAction[]]),
  ) as Record<WorkSecretaryActionGroup, WorkSecretaryAction[]>;
  for (const action of actions) groups[action.primary_group].push(action);
  return groups;
}

export function secretaryEmptyState(dashboard: WorkSecretaryDashboard) {
  if (dashboard.blocking_reason === "no_confirmed_memory") {
    return {
      title: "还没有可用于行动的已确认记忆",
      detail: "先审核来源提取出的候选记忆，再生成今天的工作建议。",
      actionLabel: "去审核记忆",
      actionTarget: "/memories",
    } as const;
  }
  if (dashboard.source_health.failed_count > 0) {
    return {
      title: "部分来源处理失败",
      detail: "先查看连续记忆管线并重试失败项，再重新生成。",
      actionLabel: "查看处理状态",
      actionTarget: "/memories",
    } as const;
  }
  return {
    title: "今天还没有生成工作建议",
    detail: "系统只会使用当前可访问、证据仍有效的已确认记忆。",
    actionLabel: "生成今日工作建议",
    actionTarget: null,
  } as const;
}
