import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import { orgAPI, type Member } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import {
  Users,
  Plus,
  Search,
  Shield,
  Crown,
  UserCheck,
  User,
  Eye,
  MoreHorizontal,
  Trash2,
  X,
  ChevronDown,
  Check,
} from "lucide-react";
import { toast } from "sonner";

export const Route = createFileRoute("/team/")({
  component: TeamPage,
  head: () => ({
    meta: [
      { title: "团队协作 · MDOS" },
      { name: "description", content: "企业团队协作中心：成员管理、角色权限、团队动态。" },
    ],
  }),
});

const roleIcons: Record<string, any> = {
  owner: Crown,
  admin: Shield,
  manager: UserCheck,
  member: User,
  viewer: Eye,
};

const roleColors: Record<string, string> = {
  owner: "bg-gold/12 text-gold",
  admin: "bg-chart-1/12 text-chart-1",
  manager: "bg-chart-2/12 text-chart-2",
  member: "bg-muted text-muted-foreground",
  viewer: "bg-border text-muted-foreground",
};

const roleLabels: Record<string, string> = {
  owner: "Owner",
  admin: "Admin",
  manager: "Manager",
  member: "Member",
  viewer: "Viewer",
};

const roleOptions = ["viewer", "member", "manager", "admin"];

const rolePermissions: Record<string, string[]> = {
  owner: ["读写全部数据", "管理成员与角色", "管理项目/任务", "查看经营分析"],
  admin: ["读写全部数据", "管理成员与角色", "管理项目/任务", "查看经营分析"],
  manager: ["读写全部数据", "管理项目/任务", "查看经营分析"],
  member: ["读写任务与文档", "查看经营分析"],
  viewer: ["只读查看全部数据"],
};

function TeamPage() {
  const { org, permissions, user } = useAuth();
  const [members, setMembers] = useState<Member[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");

  const canManageMembers = permissions?.can_manage_members === true;

  // Invite dialog
  const [showInvite, setShowInvite] = useState(false);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("member");
  const [inviting, setInviting] = useState(false);
  const [inviteLink, setInviteLink] = useState("");

  const loadMembers = () => {
    if (!org) return;
    orgAPI.members(org.id).then(setMembers).catch(console.error);
  };

  useEffect(() => {
    if (!org) return;
    orgAPI
      .members(org.id)
      .then(setMembers)
      .catch(console.error)
      .finally(() => setLoading(false));
  }, [org]);

  const handleInvite = async () => {
    if (!org || !inviteEmail.trim()) return;
    setInviting(true);
    try {
      const result = await orgAPI.addMember(org.id, {
        email: inviteEmail.trim(),
        role: inviteRole,
      });
      if (result.invitation_token) {
        setInviteLink(
          `${window.location.origin}/login?invite=${encodeURIComponent(result.invitation_token)}`,
        );
        toast.success("一次性邀请链接已生成");
      } else {
        toast.success(`已添加成员 ${inviteEmail.trim()}`);
        setShowInvite(false);
        setInviteEmail("");
        setInviteRole("member");
        loadMembers();
      }
    } catch (e: any) {
      toast.error(e?.message || "添加成员失败");
    } finally {
      setInviting(false);
    }
  };

  const handleRoleChange = async (member: Member, role: string) => {
    if (!org) return;
    try {
      await orgAPI.updateMember(org.id, member.id, { role });
      toast.success(`${member.full_name || member.email} 已设为 ${roleLabels[role] || role}`);
      loadMembers();
    } catch (e: any) {
      toast.error(e?.message || "修改角色失败");
    }
  };

  const handleRemove = async (member: Member) => {
    if (!org || !confirm(`确定移除成员 ${member.full_name || member.email} 吗？`)) return;
    try {
      await orgAPI.removeMember(org.id, member.id);
      toast.success("成员已移除");
      loadMembers();
    } catch (e: any) {
      toast.error(e?.message || "移除成员失败");
    }
  };

  const filtered = members.filter(
    (m) =>
      m.full_name?.toLowerCase().includes(query.toLowerCase()) ||
      m.email?.toLowerCase().includes(query.toLowerCase()),
  );

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <div className="text-sm text-muted-foreground">Loading...</div>
      </div>
    );
  }

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto">
          {/* Header */}
          <div className="border-b border-border px-8 pt-8 pb-6">
            <div className="flex items-start justify-between">
              <div>
                <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
                  Team Collaboration
                </div>
                <h1 className="mt-1 font-display text-[32px] leading-none tracking-tight">
                  团队协作中心
                </h1>
                <p className="mt-2 text-[14px] text-muted-foreground">
                  管理团队成员、角色权限与协作动态
                </p>
              </div>
              {canManageMembers && (
                <button
                  onClick={() => setShowInvite(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3.5 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90"
                >
                  <Plus className="h-4 w-4" />
                  邀请成员
                </button>
              )}
            </div>
          </div>

          {/* Stats */}
          <div className="px-8 py-6">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
              <StatCard
                label="总成员"
                value={members.length.toString()}
                icon={Users}
                color="chart-1"
              />
              <StatCard
                label="Owner"
                value={members.filter((m) => m.role === "owner").length.toString()}
                icon={Crown}
                color="gold"
              />
              <StatCard
                label="Admin"
                value={members.filter((m) => m.role === "admin").length.toString()}
                icon={Shield}
                color="chart-2"
              />
              <StatCard
                label="Viewer"
                value={members.filter((m) => m.role === "viewer").length.toString()}
                icon={Eye}
                color="muted"
              />
            </div>
          </div>

          {/* Member List */}
          <div className="px-8 pb-8">
            <div className="rounded-xl border border-border bg-card shadow-card">
              <div className="border-b border-border px-5 py-4 flex items-center justify-between">
                <div>
                  <h2 className="text-[16px] font-semibold text-foreground">团队成员</h2>
                  <p className="mt-0.5 text-[12px] text-muted-foreground">
                    {members.length} 位成员
                  </p>
                  <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-muted-foreground/80">
                    {Object.entries(roleLabels).map(([key, label]) => (
                      <span key={key} className="inline-flex items-center gap-1">
                        <span
                          className={cn("h-1.5 w-1.5 rounded-full", roleColors[key]?.split(" ")[0])}
                        />
                        {label}
                        <span className="text-muted-foreground/50">
                          · {rolePermissions[key]?.length ?? 0} 项权限
                        </span>
                      </span>
                    ))}
                  </div>
                </div>
                <div className="relative w-[260px]">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                  <input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="搜索成员…"
                    className="h-8 w-full rounded-md border border-border bg-surface pl-8 pr-3 text-[12px] outline-none focus:border-ring"
                  />
                </div>
              </div>

              <div className="divide-y divide-border">
                {filtered.map((member) => {
                  const RoleIcon = roleIcons[member.role] || User;
                  const roleColor = roleColors[member.role] || roleColors.member;
                  const initials = member.full_name
                    ? member.full_name
                        .split(" ")
                        .map((n) => n[0])
                        .join("")
                        .toUpperCase()
                        .slice(0, 2)
                    : "U";
                  const isSelf = member.user_id === user?.id;

                  return (
                    <div
                      key={member.id}
                      className="flex items-center gap-4 px-5 py-4 hover:bg-surface-2/50 transition"
                    >
                      <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[image:var(--gradient-executive)] text-[12px] font-semibold text-white">
                        {initials}
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-[13.5px] font-medium text-foreground">
                            {member.full_name || "Unknown"}
                          </span>
                          {isSelf && (
                            <span className="text-[10px] text-muted-foreground">(我)</span>
                          )}
                          <span
                            className={cn(
                              "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium",
                              roleColor,
                            )}
                          >
                            <RoleIcon className="h-3 w-3" />
                            {roleLabels[member.role] || member.role}
                          </span>
                        </div>
                        <div className="mt-0.5 text-[12px] text-muted-foreground">
                          {member.email || "—"}
                        </div>
                        <div className="mt-1.5 flex flex-wrap items-center gap-1">
                          {(rolePermissions[member.role] || []).map((perm) => (
                            <span
                              key={perm}
                              className="inline-flex items-center gap-1 rounded border border-border/70 bg-surface/70 px-1.5 py-0.5 text-[10px] text-muted-foreground"
                            >
                              <Check className="h-2.5 w-2.5 text-success" />
                              {perm}
                            </span>
                          ))}
                        </div>
                      </div>
                      <div className="text-[11px] text-muted-foreground">
                        加入于 {new Date(member.joined_at).toLocaleDateString()}
                      </div>
                      {canManageMembers && member.role !== "owner" ? (
                        <div className="flex items-center gap-2">
                          <div className="relative">
                            <select
                              value={member.role}
                              onChange={(e) => handleRoleChange(member, e.target.value)}
                              disabled={isSelf}
                              className="h-8 appearance-none rounded-md border border-border bg-surface pl-2.5 pr-7 text-[11.5px] font-medium text-foreground outline-none focus:border-ring disabled:opacity-50"
                            >
                              {roleOptions.map((r) => (
                                <option key={r} value={r}>
                                  {roleLabels[r]}
                                </option>
                              ))}
                            </select>
                            <ChevronDown className="pointer-events-none absolute right-2 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                          </div>
                          <button
                            onClick={() => handleRemove(member)}
                            disabled={isSelf}
                            title="移除成员"
                            className="flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-danger/10 hover:text-danger transition disabled:opacity-40"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      ) : (
                        <button className="flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-surface hover:text-foreground">
                          <MoreHorizontal className="h-4 w-4" />
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

        </div>
      </div>

      {/* Invite Dialog */}
      {showInvite && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
          <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-xl">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-[16px] font-semibold text-foreground">邀请成员</h3>
              <button
                onClick={() => {
                  setShowInvite(false);
                  setInviteLink("");
                }}
                className="rounded-md p-1 hover:bg-muted"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-4">
              {!inviteLink && (
                <div>
                  <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                    邮箱
                  </label>
                  <input
                    value={inviteEmail}
                    onChange={(e) => setInviteEmail(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleInvite()}
                    placeholder="member@example.com"
                    className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                    autoFocus
                  />
                </div>
              )}
              {!inviteLink && (
                <div>
                  <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                    角色
                  </label>
                  <select
                    value={inviteRole}
                    onChange={(e) => setInviteRole(e.target.value)}
                    className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                  >
                    <option value="viewer">Viewer · 只读权限</option>
                    <option value="member">Member · 读写</option>
                    <option value="manager">Manager · 管理内容</option>
                    {permissions?.is_owner && <option value="admin">Admin · 管理员</option>}
                  </select>
                </div>
              )}
              {!inviteLink && (
                <p className="text-[11.5px] text-muted-foreground">
                  未注册用户会收到一次性邀请链接，由本人设置密码；系统不再创建固定初始密码。
                </p>
              )}
              {inviteLink && (
                <div className="space-y-2 rounded-lg border border-success/30 bg-success/5 p-3">
                  <div className="text-[12px] font-medium text-success">
                    一次性邀请链接（48 小时有效）
                  </div>
                  <div className="break-all rounded-md bg-background p-2 font-mono text-[10.5px] text-muted-foreground">
                    {inviteLink}
                  </div>
                  <button
                    onClick={() =>
                      navigator.clipboard
                        .writeText(inviteLink)
                        .then(() => toast.success("邀请链接已复制"))
                    }
                    className="rounded-md border border-border px-2.5 py-1.5 text-[11px] hover:bg-surface"
                  >
                    复制邀请链接
                  </button>
                </div>
              )}
              <div className="flex gap-2 pt-2">
                <button
                  onClick={() => {
                    setShowInvite(false);
                    setInviteLink("");
                  }}
                  className="flex-1 rounded-lg border border-border px-3 py-2 text-[13px] font-medium hover:bg-muted"
                >
                  {inviteLink ? "完成" : "取消"}
                </button>
                {!inviteLink && (
                  <button
                    onClick={handleInvite}
                    disabled={!inviteEmail.trim() || inviting}
                    className="flex-1 rounded-lg bg-primary px-3 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                  >
                    {inviting ? "邀请中..." : "邀请"}
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function StatCard({
  label,
  value,
  icon: Icon,
  color,
}: {
  label: string;
  value: string;
  icon: any;
  color: string;
}) {
  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="flex items-center justify-between">
        <span className="text-[12px] text-muted-foreground">{label}</span>
        <div
          className={cn("flex h-8 w-8 items-center justify-center rounded-lg", `bg-${color}/12`)}
        >
          <Icon className={cn("h-4 w-4", `text-${color}`)} />
        </div>
      </div>
      <div className="mt-2 text-[24px] font-semibold tabular-nums">{value}</div>
    </div>
  );
}
