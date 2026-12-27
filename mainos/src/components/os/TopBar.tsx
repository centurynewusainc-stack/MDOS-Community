import { Plus, LogOut, User, Settings } from "lucide-react";
import { useRouterState, useRouter } from "@tanstack/react-router";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useState, useEffect, useRef } from "react";
import { NotificationBell } from "@/components/os/NotificationBell";
import { GlobalSearch } from "@/components/os/GlobalSearch";

const crumbs: Record<string, [string, string]> = {
  "/": ["驾驶舱", "CEO 决策中心"],
  "/knowledge": ["知识库", "文档浏览"],
  "/agents": ["AI Agent", "智能体中心"],
  "/projects": ["项目空间", "执行看板"],
  "/workflows": ["工作流", "流程自动化"],
  "/memories": ["连续记忆", "记忆管理"],
  "/continuity": ["连续事项", "邮件与日历线索"],
  "/daily": ["每日行动", "行动与简报"],
  "/decisions": ["决策空间", "分析与复盘"],
  "/email": ["邮件中心", "邮件线索"],
  "/calendar": ["日历", "日程线索"],
  "/meetings": ["会议纪要", "会议信息"],
  "/executions": ["执行中心", "任务推进"],
  "/growth": ["成长仪表盘", "个人成长"],
  "/executive": ["高管仪表盘", "经营判断"],
  "/timeline": ["时间线", "关键变化"],
  "/search": ["全局搜索", "搜索结果"],
  "/notifications": ["通知中心", "消息"],
  "/analytics": ["数据分析", "业务洞察"],
  "/team": ["团队协作", "成员管理"],
  "/settings": ["设置中心", "系统配置"],
  "/login": ["登录", ""],
};

export function TopBar() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const [section, page] = crumbs[pathname] ?? crumbs["/"];
  const { user, org, logout, permissions, role } = useAuth();
  const router = useRouter();
  const [showUserMenu, setShowUserMenu] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setShowUserMenu(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const initials = user?.full_name
    ? user.full_name
        .split(" ")
        .map((n) => n[0])
        .join("")
        .toUpperCase()
        .slice(0, 2)
    : "U";

  return (
    <header className="flex h-14 items-center gap-4 border-b border-border bg-surface/70 backdrop-blur px-6">
      <div className="flex items-center gap-2 text-[13px] text-muted-foreground">
        <span>{section}</span>
        {page && (
          <>
            <span className="text-border-strong">/</span>
            <span className="text-foreground font-medium">{page}</span>
          </>
        )}
      </div>

      <div className="flex-1" />

      {/* Global Search */}
      {org && <GlobalSearch orgId={org.id} />}

      {/* Notifications */}
      {org && <NotificationBell orgId={org.id} />}

      {/* New button */}
      {permissions?.can_write !== false && (
        <button
          onClick={() => router.navigate({ to: "/knowledge" })}
          className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-primary px-3.5 text-[13px] font-medium text-primary-foreground hover:opacity-90 transition"
        >
          <Plus className="h-3.5 w-3.5" />
          新建
        </button>
      )}

      {/* User Menu */}
      <div className="relative" ref={menuRef}>
        <button
          onClick={() => setShowUserMenu(!showUserMenu)}
          className="ml-1 flex items-center gap-2.5 pl-4 border-l border-border hover:opacity-80 transition"
        >
          <div className="flex h-8 w-8 items-center justify-center rounded-full bg-[image:var(--gradient-executive)] text-[12px] font-semibold text-white">
            {initials}
          </div>
          <div className="hidden lg:block text-left">
            <div className="text-[12.5px] font-medium leading-tight">
              {user?.full_name || "User"}
            </div>
            <div className="text-[10.5px] text-muted-foreground leading-tight">
              {org?.name || ""}
            </div>
          </div>
        </button>

        {showUserMenu && (
          <div className="absolute right-0 top-full mt-2 w-56 rounded-lg border border-border bg-card shadow-lg z-50 overflow-hidden py-1">
            <div className="px-3 py-2 border-b border-border">
              <div className="text-[13px] font-medium text-foreground">{user?.full_name}</div>
              <div className="text-[11px] text-muted-foreground">{user?.email}</div>
              {role && (
                <span className="mt-1 inline-flex items-center rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium capitalize text-muted-foreground">
                  {role}
                </span>
              )}
            </div>
            <button
              onClick={() => {
                setShowUserMenu(false);
                router.navigate({ to: "/settings" });
              }}
              className="w-full flex items-center gap-2.5 px-3 py-2 text-[13px] text-foreground hover:bg-muted transition"
            >
              <Settings className="h-4 w-4 text-muted-foreground" />
              设置中心
            </button>
            <button
              onClick={() => {
                setShowUserMenu(false);
                logout();
              }}
              className="w-full flex items-center gap-2.5 px-3 py-2 text-[13px] text-danger hover:bg-danger/5 transition"
            >
              <LogOut className="h-4 w-4" />
              退出登录
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
