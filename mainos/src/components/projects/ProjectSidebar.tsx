import { useState } from "react";
import { cn } from "@/lib/utils";
import { FolderKanban, Star, Plus, Users, X } from "lucide-react";
import { projectAPI, orgAPI, type Project } from "@/lib/api/client";
import { toast } from "sonner";

const healthDot = {
  on_track: "bg-success",
  at_risk: "bg-gold",
  off_track: "bg-danger",
};

export function ProjectSidebar({
  orgId,
  projects,
  activeProjectId,
  onSelect,
  onProjectsChanged,
}: {
  orgId: string;
  projects: Project[];
  activeProjectId: string | null;
  onSelect: (projectId: string) => void;
  onProjectsChanged: () => void;
}) {
  const [showCreate, setShowCreate] = useState(false);
  const [showInvite, setShowInvite] = useState(false);
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [quarter, setQuarter] = useState("");
  const [budget, setBudget] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("member");
  const [busy, setBusy] = useState(false);

  async function handleCreate() {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const generatedCode = code.trim() || `ZP-${String(projects.length + 1).padStart(2, "0")}`;
      await projectAPI.create(orgId, {
        code: generatedCode,
        name: name.trim(),
        quarter: quarter.trim() || undefined,
        budget: budget.trim() || undefined,
      });
      toast.success("项目已创建");
      setShowCreate(false);
      setName("");
      setCode("");
      setQuarter("");
      setBudget("");
      await onProjectsChanged();
    } catch (e: any) {
      toast.error(e?.message || "创建失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleInvite() {
    if (!inviteEmail.trim()) return;
    setBusy(true);
    try {
      await orgAPI.addMember(orgId, { email: inviteEmail.trim(), role: inviteRole });
      toast.success("邀请已发送");
      setShowInvite(false);
      setInviteEmail("");
    } catch (e: any) {
      toast.error(e?.message || "邀请失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="hidden lg:flex h-full w-[260px] shrink-0 flex-col border-r border-border bg-surface/40">
      <div className="flex items-center justify-between px-4 pt-4 pb-2">
        <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">
          我的项目
        </div>
        <button
          onClick={() => setShowCreate(true)}
          className="flex h-5 w-5 items-center justify-center rounded text-muted-foreground hover:bg-surface-2 hover:text-foreground"
        >
          <Plus className="h-3.5 w-3.5" />
        </button>
      </div>

      <nav className="px-2 space-y-0.5 overflow-y-auto">
        {projects.map((p) => {
          const active = p.id === activeProjectId;
          return (
            <button
              key={p.id}
              onClick={() => onSelect(p.id)}
              className={cn(
                "w-full flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition",
                active
                  ? "bg-accent/60 text-foreground shadow-[inset_0_0_0_1px_var(--color-border)]"
                  : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
              )}
            >
              <span
                className={cn(
                  "flex h-7 w-7 items-center justify-center rounded-md",
                  active
                    ? "bg-[image:var(--gradient-executive)] text-white"
                    : "bg-surface-2 text-muted-foreground",
                )}
              >
                <FolderKanban className="h-3.5 w-3.5" />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className={cn("h-1.5 w-1.5 rounded-full", healthDot[p.health])} />
                  <span className="text-[12.5px] font-medium truncate">{p.name}</span>
                </div>
                <div className="text-[10.5px] text-muted-foreground tabular-nums">
                  {p.code} · {p.progress}%
                </div>
              </div>
              {active && <Star className="h-3 w-3 text-gold" />}
            </button>
          );
        })}
      </nav>

      <div className="m-3 mt-auto rounded-lg border border-border bg-surface p-3">
        <div className="flex items-center gap-2 text-[12px] font-medium">
          <Users className="h-3.5 w-3.5 text-gold" /> 邀请协作者
        </div>
        <p className="mt-1 text-[11px] text-muted-foreground leading-relaxed">
          让更多成员加入项目空间，一起沉淀与执行。
        </p>
        <button
          onClick={() => setShowInvite(true)}
          className="mt-2 w-full rounded-md bg-primary py-1.5 text-[11.5px] font-medium text-primary-foreground hover:opacity-90"
        >
          发送邀请
        </button>
      </div>

      {showCreate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
          <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-xl">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-[16px] font-semibold text-foreground">新建项目</h3>
              <button
                onClick={() => setShowCreate(false)}
                className="rounded-md p-1 hover:bg-muted"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-4">
              <div>
                <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                  项目名称
                </label>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="如：2026 战略落地"
                  className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                  autoFocus
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                    项目编号
                  </label>
                  <input
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder={`如 ZP-${String(projects.length + 1).padStart(2, "0")}`}
                    className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                    季度
                  </label>
                  <input
                    value={quarter}
                    onChange={(e) => setQuarter(e.target.value)}
                    placeholder="如 FY26 · Q3"
                    className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                  />
                </div>
              </div>
              <div>
                <label className="mb-1.5 block text-[13px] font-medium text-foreground">预算</label>
                <input
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  placeholder="如 ¥ 1M / 2M"
                  className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                />
              </div>
              <div className="flex gap-2 pt-2">
                <button
                  onClick={() => setShowCreate(false)}
                  className="flex-1 rounded-lg border border-border px-3 py-2 text-[13px] font-medium hover:bg-muted"
                >
                  取消
                </button>
                <button
                  onClick={handleCreate}
                  disabled={!name.trim() || busy}
                  className="flex-1 rounded-lg bg-primary px-3 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                >
                  {busy ? "创建中..." : "创建"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {showInvite && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
          <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-xl">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-[16px] font-semibold text-foreground">邀请协作者</h3>
              <button
                onClick={() => setShowInvite(false)}
                className="rounded-md p-1 hover:bg-muted"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-4">
              <div>
                <label className="mb-1.5 block text-[13px] font-medium text-foreground">邮箱</label>
                <input
                  type="email"
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  placeholder="collaborator@example.com"
                  className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                  autoFocus
                />
              </div>
              <div>
                <label className="mb-1.5 block text-[13px] font-medium text-foreground">角色</label>
                <select
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value)}
                  className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                >
                  <option value="member">成员</option>
                  <option value="manager">经理</option>
                  <option value="viewer">访客（只读）</option>
                </select>
              </div>
              <div className="flex gap-2 pt-2">
                <button
                  onClick={() => setShowInvite(false)}
                  className="flex-1 rounded-lg border border-border px-3 py-2 text-[13px] font-medium hover:bg-muted"
                >
                  取消
                </button>
                <button
                  onClick={handleInvite}
                  disabled={!inviteEmail.trim() || busy}
                  className="flex-1 rounded-lg bg-primary px-3 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                >
                  {busy ? "发送中..." : "发送邀请"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
