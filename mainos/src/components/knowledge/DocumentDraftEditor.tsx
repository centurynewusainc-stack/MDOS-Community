import { useState } from "react";
import { Save, X } from "lucide-react";

import { MarkdownEditor } from "@/components/editor/MarkdownEditor";
import type { Folder } from "@/lib/api/client";
import type { DocumentDraft } from "./document-draft";
import { validateDocumentDraft } from "./document-draft";

export function DocumentDraftEditor({
  draft,
  folders,
  onChange,
  onSave,
  onCancel,
}: {
  draft: DocumentDraft;
  folders: Folder[];
  onChange: (draft: DocumentDraft) => void;
  onSave: (draft: DocumentDraft) => Promise<void>;
  onCancel: () => void;
}) {
  const [newTag, setNewTag] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const addTag = () => {
    const value = newTag.trim();
    if (!value) return;
    onChange({ ...draft, tags: [...new Set([...draft.tags, value])] });
    setNewTag("");
  };

  const save = async () => {
    const validation = validateDocumentDraft(draft);
    if (!validation.valid) {
      setError(validation.message);
      return;
    }
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      await onSave(draft);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "保存失败，请稍后重试");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex bg-background/95 backdrop-blur-sm">
      <section className="mx-auto flex h-full w-full max-w-[1500px] flex-col border-x border-border bg-background shadow-2xl">
        <header className="flex items-center justify-between border-b border-border px-6 py-4">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-[0.16em] text-muted-foreground">
              未保存的 Markdown 文档
            </p>
            <h2 className="mt-1 text-[18px] font-semibold text-foreground">新建文档</h2>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onCancel}
              disabled={saving}
              className="inline-flex h-9 items-center gap-1.5 rounded-md border border-border bg-surface px-3 text-[13px] font-medium hover:bg-surface-2 disabled:opacity-50"
            >
              <X className="h-4 w-4" /> 取消
            </button>
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving}
              className="inline-flex h-9 items-center gap-1.5 rounded-md bg-primary px-4 text-[13px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              <Save className="h-4 w-4" /> {saving ? "保存中…" : "保存文档"}
            </button>
          </div>
        </header>

        <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_280px]">
          <main className="min-h-0 overflow-y-auto px-6 py-5">
            <label className="block text-[12px] font-medium text-muted-foreground">文档标题</label>
            <input
              autoFocus
              value={draft.title}
              onChange={(event) => onChange({ ...draft, title: event.target.value })}
              placeholder="例如：9 月产品复盘与下一步行动"
              className="mb-5 mt-2 h-12 w-full border-0 border-b border-border bg-transparent px-0 text-[24px] font-semibold text-foreground outline-none placeholder:text-muted-foreground/50 focus:border-primary"
            />
            <MarkdownEditor
              content={draft.content}
              onChange={(content) => onChange({ ...draft, content })}
            />
          </main>

          <aside className="border-l border-border bg-surface/40 px-5 py-5">
            <div className="space-y-5">
              <label className="block">
                <span className="text-[12px] font-medium text-muted-foreground">所属文件夹</span>
                <select
                  value={draft.folderId}
                  onChange={(event) => onChange({ ...draft, folderId: event.target.value })}
                  className="mt-2 h-9 w-full rounded-md border border-border bg-background px-2.5 text-[13px] outline-none focus:border-primary"
                >
                  <option value="">未分类</option>
                  {folders.map((folder) => (
                    <option key={folder.id} value={folder.id}>
                      {folder.name}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block">
                <span className="text-[12px] font-medium text-muted-foreground">可见范围</span>
                <select
                  value={draft.visibility}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      visibility: event.target.value as DocumentDraft["visibility"],
                    })
                  }
                  className="mt-2 h-9 w-full rounded-md border border-border bg-background px-2.5 text-[13px] outline-none focus:border-primary"
                >
                  <option value="organization">组织内可见</option>
                  <option value="private">仅自己可见</option>
                </select>
              </label>

              <div>
                <span className="text-[12px] font-medium text-muted-foreground">标签</span>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {draft.tags.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() =>
                        onChange({ ...draft, tags: draft.tags.filter((value) => value !== tag) })
                      }
                      className="rounded border border-border bg-background px-2 py-1 text-[11px] text-foreground hover:border-destructive/50"
                      title="点击删除"
                    >
                      #{tag} ×
                    </button>
                  ))}
                </div>
                <div className="mt-2 flex gap-2">
                  <input
                    value={newTag}
                    onChange={(event) => setNewTag(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        addTag();
                      }
                    }}
                    placeholder="输入标签后回车"
                    className="h-9 min-w-0 flex-1 rounded-md border border-border bg-background px-2.5 text-[12px] outline-none focus:border-primary"
                  />
                </div>
              </div>

              <div className="rounded-md border border-border bg-background p-3 text-[11px] leading-5 text-muted-foreground">
                保存前不会创建空记录。保存成功后才进入知识库，并在后台建立索引。
              </div>
              {error && (
                <div
                  role="alert"
                  className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-[12px] text-destructive"
                >
                  {error}
                </div>
              )}
            </div>
          </aside>
        </div>
      </section>
    </div>
  );
}
