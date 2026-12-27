import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { DecisionAssumption } from "@/lib/api/client";

export interface RetrospectiveDraft {
  actual_outcome: string;
  result: "better" | "as_expected" | "worse" | "inconclusive";
  lessons_learned: string;
  what_worked?: string;
  what_failed?: string;
  assumptions_confirmed: string[];
  assumptions_refuted: string[];
  applicable_situation?: string;
  anti_pattern?: string;
  next_review_at?: string;
}

export function DecisionRetrospectiveForm({
  busy,
  assumptions,
  onSave,
  onCancel,
}: {
  busy: boolean;
  assumptions: DecisionAssumption[];
  onSave: (draft: RetrospectiveDraft) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState<RetrospectiveDraft>({
    actual_outcome: "",
    result: "as_expected",
    lessons_learned: "",
    assumptions_confirmed: [],
    assumptions_refuted: [],
  });
  const setAssumption = (id: string, outcome: "confirmed" | "refuted" | "open") =>
    setDraft((current) => ({
      ...current,
      assumptions_confirmed:
        outcome === "confirmed"
          ? [...current.assumptions_confirmed.filter((item) => item !== id), id]
          : current.assumptions_confirmed.filter((item) => item !== id),
      assumptions_refuted:
        outcome === "refuted"
          ? [...current.assumptions_refuted.filter((item) => item !== id), id]
          : current.assumptions_refuted.filter((item) => item !== id),
    }));
  return (
    <form
      className="space-y-3 rounded-xl border bg-card p-4"
      onSubmit={(event) => {
        event.preventDefault();
        onSave(draft);
      }}
    >
      <div>
        <h3 className="font-semibold">追加一次复盘</h3>
        <p className="mt-1 text-xs text-muted-foreground">复盘是追加记录，不会覆盖此前结论。</p>
      </div>
      <Textarea
        required
        value={draft.actual_outcome}
        onChange={(event) => setDraft({ ...draft, actual_outcome: event.target.value })}
        placeholder="实际发生了什么？"
      />
      {assumptions.length > 0 && (
        <fieldset className="space-y-2 rounded-md border p-3 text-sm">
          <legend className="px-1 font-medium">本次假设结论</legend>
          {assumptions.map((assumption) => {
            const value = draft.assumptions_confirmed.includes(assumption.id)
              ? "confirmed"
              : draft.assumptions_refuted.includes(assumption.id)
                ? "refuted"
                : "open";
            return (
              <label key={assumption.id} className="grid gap-1 md:grid-cols-[1fr_140px]">
                <span>{assumption.content}</span>
                <select
                  className="h-8 rounded-md border bg-background px-2"
                  value={value}
                  onChange={(event) =>
                    setAssumption(
                      assumption.id,
                      event.target.value as "confirmed" | "refuted" | "open",
                    )
                  }
                >
                  <option value="open">暂不判断</option>
                  <option value="confirmed">已确认</option>
                  <option value="refuted">已推翻</option>
                </select>
              </label>
            );
          })}
        </fieldset>
      )}
      <select
        className="h-9 w-full rounded-md border bg-background px-3 text-sm"
        value={draft.result}
        onChange={(event) =>
          setDraft({ ...draft, result: event.target.value as RetrospectiveDraft["result"] })
        }
      >
        <option value="better">优于预期</option>
        <option value="as_expected">符合预期</option>
        <option value="worse">差于预期</option>
        <option value="inconclusive">证据不足</option>
      </select>
      <Textarea
        value={draft.what_worked ?? ""}
        onChange={(event) => setDraft({ ...draft, what_worked: event.target.value })}
        placeholder="什么做对了？"
      />
      <Textarea
        value={draft.applicable_situation ?? ""}
        onChange={(event) => setDraft({ ...draft, applicable_situation: event.target.value })}
        placeholder="这条经验适用于什么场景？"
      />
      <Textarea
        value={draft.anti_pattern ?? ""}
        onChange={(event) => setDraft({ ...draft, anti_pattern: event.target.value })}
        placeholder="应避免重复的反模式是什么？"
      />
      <label className="space-y-1 text-sm">
        <span className="font-medium">下次复盘日期（可选）</span>
        <Input
          type="date"
          value={draft.next_review_at ?? ""}
          onChange={(event) => setDraft({ ...draft, next_review_at: event.target.value })}
        />
      </label>
      <Textarea
        value={draft.what_failed ?? ""}
        onChange={(event) => setDraft({ ...draft, what_failed: event.target.value })}
        placeholder="什么没有奏效？"
      />
      <Textarea
        required
        value={draft.lessons_learned}
        onChange={(event) => setDraft({ ...draft, lessons_learned: event.target.value })}
        placeholder="可以复用的经验是什么？"
      />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onCancel}>
          取消
        </Button>
        <Button
          type="submit"
          disabled={busy || !draft.actual_outcome.trim() || !draft.lessons_learned.trim()}
        >
          保存复盘
        </Button>
      </div>
    </form>
  );
}
