export function cockpitHeroCopy({
  aiLabel,
  documentCount,
  messageCount,
  insightCount,
}: {
  aiLabel: string;
  documentCount: number;
  messageCount: number;
  insightCount: number;
}) {
  return {
    badge: `${aiLabel} · 知识库 ${documentCount} 篇`,
    summary:
      insightCount > 0
        ? `当前系统已从 ${documentCount} 份文档与 ${messageCount} 条消息中整理出 ${insightCount} 项经营提示。`
        : "当前还没有可汇总的经营提示；先补充文档或项目数据，再进入每日行动生成建议。",
  };
}
