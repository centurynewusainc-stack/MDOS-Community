import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeRaw from "rehype-raw";
import { cn } from "@/lib/utils";
import type { OrganizeGroup, OrganizePlan } from "@/lib/api/client";
import {
  Sparkles,
  Wand2,
  X,
  Check,
  ChevronDown,
  ChevronRight,
  GitMerge,
  Trash2,
  FileText,
  Loader2,
} from "lucide-react";

type Props = {
  plan: OrganizePlan | null;
  running: boolean;
  onConfirm: (group: OrganizeGroup) => void;
  onIgnore: (groupId: string) => void;
  onClose: () => void;
};

export function OrganizePanel({ plan, running, onConfirm, onIgnore, onClose }: Props) {
  const [expanded, setExpanded] = useState<string | null>(null);

  if (running) {
    return (
      <div className="mb-8 rounded-xl border border-gold/30 bg-gold/[0.04] p-4 flex items-center gap-3">
        <Loader2 className="h-4 w-4 text-gold animate-spin" />
        <span className="text-[13px] text-foreground">
          AI 正在扫描知识库并整理重复文档，请稍候…
        </span>
      </div>
    );
  }

  if (!plan) return null;

  return (
    <div className="mb-8 rounded-xl border border-gold/40 bg-gold/[0.05] overflow-hidden">
      {/* Header */}
      <div className="flex items-center gap-2 px-4 py-3 border-b border-gold/20">
        <Wand2 className="h-4 w-4 text-gold" />
        <div className="flex-1 min-w-0">
          <div className="text-[13px] font-semibold text-foreground">AI 一键整理</div>
          <div className="text-[11.5px] text-muted-foreground truncate">{plan.summary}</div>
        </div>
        <button
          onClick={onClose}
          title="关闭整理面板"
          className="flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground hover:bg-gold/10 hover:text-foreground transition"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Groups */}
      <div className="divide-y divide-border/60">
        {plan.groups.map((g) => {
          const isOpen = expanded === g.group_id;
          return (
            <div key={g.group_id} className="px-4 py-3">
              {/* Group header */}
              <div className="flex items-start gap-3">
                <button
                  onClick={() => setExpanded(isOpen ? null : g.group_id)}
                  className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-surface transition"
                >
                  {isOpen ? (
                    <ChevronDown className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" />
                  )}
                </button>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-foreground">
                    <GitMerge className="h-3.5 w-3.5 text-gold shrink-0" />
                    <span className="truncate">{g.master.title}</span>
                    <span className="text-muted-foreground font-normal">← 合并</span>
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-muted-foreground">
                    <span className="inline-flex items-center gap-1">
                      <Trash2 className="h-3 w-3" />
                      {g.duplicates.map((d) => (
                        <span key={d.id} className="truncate max-w-[140px]" title={d.reason}>
                          {d.title}
                        </span>
                      ))}
                      <span className="text-[10.5px] opacity-70">
                        ({Math.round((g.duplicates[0]?.similarity ?? 0) * 100)}%)
                      </span>
                    </span>
                    <span className="text-success inline-flex items-center gap-0.5">
                      +{g.add_count} 增
                    </span>
                    <span className="text-destructive inline-flex items-center gap-0.5">
                      -{g.del_count} 删
                    </span>
                    {g.note && <span className="text-gold truncate">备注：{g.note}</span>}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    onClick={() => onConfirm(g)}
                    className="inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1.5 text-[11.5px] font-medium text-primary-foreground hover:opacity-90 transition"
                  >
                    <Check className="h-3 w-3" /> 确认合并
                  </button>
                  <button
                    onClick={() => onIgnore(g.group_id)}
                    className="inline-flex items-center gap-1 rounded-md border border-border px-2.5 py-1.5 text-[11.5px] font-medium text-muted-foreground hover:bg-surface hover:text-foreground transition"
                  >
                    忽略
                  </button>
                </div>
              </div>

              {/* Diff preview */}
              {isOpen && (
                <div className="mt-3 ml-9 rounded-lg border border-border bg-surface/60 p-3">
                  <div className="mb-2 flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
                    <Sparkles className="h-3 w-3 text-gold" />
                    合并预览（绿色=新增，删除线=移除）
                  </div>
                  <div className="max-h-[360px] overflow-y-auto">
                    <div className="markdown-body prose-doc prose-compact">
                      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeRaw]}>
                        {g.merged_content}
                      </ReactMarkdown>
                    </div>
                  </div>
                </div>
              )}

              {/* Classification suggestion */}
              {g.classification && (
                <div className="mt-2 ml-9 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                  <FileText className="h-3 w-3 text-gold" />
                  <span>
                    建议分类：
                    <span className="text-foreground">{g.classification.category || "—"}</span>
                    {g.classification.folder_name && (
                      <span className="text-muted-foreground">
                        （{g.classification.folder_name}）
                      </span>
                    )}
                  </span>
                  {Array.isArray(g.classification.labels) &&
                    g.classification.labels.map((l: string) => (
                      <span
                        key={l}
                        className={cn(
                          "inline-flex rounded px-1.5 py-0.5 text-[10px] border border-border bg-surface",
                        )}
                      >
                        #{l}
                      </span>
                    ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
