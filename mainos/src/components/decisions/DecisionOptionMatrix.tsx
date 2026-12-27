import { Check, Pencil, RotateCcw, ShieldAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { DecisionOption } from "@/lib/api/client";

export function DecisionOptionMatrix({
  options,
  selectedOptionId,
  editable,
  onSelect,
  onEdit,
}: {
  options: DecisionOption[];
  selectedOptionId?: string | null;
  editable: boolean;
  onSelect?: (id: string) => void;
  onEdit?: (id: string) => void;
}) {
  if (options.length === 0) {
    return (
      <div className="rounded-xl border border-dashed px-4 py-8 text-center text-sm text-muted-foreground">
        还没有候选方案。先写下至少两种真实可选路径，再请求 AI 做权衡分析。
      </div>
    );
  }
  return (
    <div className="grid gap-3 xl:grid-cols-2">
      {options.map((option) => {
        const selected = selectedOptionId === option.id || option.is_selected;
        return (
          <div
            key={option.id}
            className={`relative rounded-xl border transition-all ${
              selected
                ? "border-amber-400 bg-amber-50 shadow-sm dark:bg-amber-950/20"
                : "bg-card hover:border-cyan-300"
            }`}
          >
            <button
              type="button"
              disabled={!editable}
              onClick={() => onSelect?.(option.id)}
              className="w-full rounded-xl p-4 text-left focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="font-semibold">{option.title}</p>
                  {option.description && (
                    <p className="mt-1 text-xs leading-5 text-muted-foreground">
                      {option.description}
                    </p>
                  )}
                </div>
                {selected && <Check className="h-4 w-4 shrink-0 text-amber-700" />}
              </div>
              <div className="mt-3 grid grid-cols-2 gap-3 text-xs">
                <div>
                  <p className="font-medium text-emerald-700 dark:text-emerald-300">收益</p>
                  <ul className="mt-1 space-y-1 text-muted-foreground">
                    {(option.pros ?? []).slice(0, 3).map((item) => (
                      <li key={item}>+ {item}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <p className="font-medium text-rose-700 dark:text-rose-300">代价</p>
                  <ul className="mt-1 space-y-1 text-muted-foreground">
                    {(option.cons ?? []).slice(0, 3).map((item) => (
                      <li key={item}>− {item}</li>
                    ))}
                  </ul>
                </div>
              </div>
              <div className="mt-3 flex flex-wrap gap-2 border-t pt-3 font-mono text-[10px] text-muted-foreground">
                {option.risk_level && (
                  <span className="inline-flex items-center gap-1">
                    <ShieldAlert className="h-3 w-3" />
                    {option.risk_level}
                  </span>
                )}
                {option.reversibility && (
                  <span className="inline-flex items-center gap-1">
                    <RotateCcw className="h-3 w-3" />
                    {option.reversibility}
                  </span>
                )}
                {option.cost_estimate && <span>{option.cost_estimate}</span>}
              </div>
            </button>
            {editable && onEdit && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label={`编辑方案 ${option.title}`}
                className="absolute bottom-2 right-2 h-7 px-2 text-[11px] text-muted-foreground"
                onClick={() => onEdit(option.id)}
              >
                <Pencil className="mr-1 h-3 w-3" /> 编辑
              </Button>
            )}
          </div>
        );
      })}
    </div>
  );
}
