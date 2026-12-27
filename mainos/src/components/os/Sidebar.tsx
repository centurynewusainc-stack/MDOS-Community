import { cn } from "@/lib/utils";
import { Link, useRouterState } from "@tanstack/react-router";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useEffect, useState } from "react";
import {
  capabilityForPathname,
  visibleNavigationItems,
  type ProductNavigationItem,
} from "@/lib/product-capabilities";
import { useProductCapabilities } from "@/lib/product-capabilities-provider";
import {
  LayoutDashboard,
  BookOpen,
  Bot,
  FolderKanban,
  Workflow,
  BarChart3,
  Users,
  Settings,
  Sparkles,
  ChevronsUpDown,
  ChevronsLeft,
  ChevronsRight,
  Building2,
  Brain,
  Zap,
  GitBranch,
  Mail,
  Calendar,
  MessageSquare,
  ClipboardList,
  Rocket,
  Sprout,
  Crown,
  Clock,
} from "lucide-react";

const nav = [
  {
    icon: LayoutDashboard,
    label: "驾驶舱",
    to: "/" as const,
    hint: "首页",
    capability: capabilityForPathname("/")!,
  },
  {
    icon: BookOpen,
    label: "知识库",
    to: "/knowledge" as const,
    capability: capabilityForPathname("/knowledge")!,
  },
  {
    icon: Bot,
    label: "AI Agent",
    to: "/agents" as const,
    capability: capabilityForPathname("/agents")!,
  },
  {
    icon: FolderKanban,
    label: "项目空间",
    to: "/projects" as const,
    capability: capabilityForPathname("/projects")!,
  },
  {
    icon: Workflow,
    label: "工作流",
    to: "/workflows" as const,
    capability: capabilityForPathname("/workflows")!,
  },
  {
    icon: Brain,
    label: "连续记忆",
    to: "/memories" as const,
    capability: capabilityForPathname("/memories")!,
  },
  {
    icon: MessageSquare,
    label: "连续事项",
    to: "/continuity" as const,
    capability: capabilityForPathname("/continuity")!,
  },
  {
    icon: Zap,
    label: "每日行动",
    to: "/daily" as const,
    capability: capabilityForPathname("/daily")!,
  },
  {
    icon: GitBranch,
    label: "决策空间",
    to: "/decisions" as const,
    capability: capabilityForPathname("/decisions")!,
  },
  {
    icon: Mail,
    label: "邮件中心",
    to: "/email" as const,
    capability: capabilityForPathname("/email")!,
  },
  {
    icon: Calendar,
    label: "日历",
    to: "/calendar" as const,
    capability: capabilityForPathname("/calendar")!,
  },
  {
    icon: ClipboardList,
    label: "会议纪要",
    to: "/meetings" as const,
    capability: capabilityForPathname("/meetings")!,
  },
  {
    icon: Rocket,
    label: "执行中心",
    to: "/executions" as const,
    capability: capabilityForPathname("/executions")!,
  },
  {
    icon: Sprout,
    label: "成长仪表盘",
    to: "/growth" as const,
    capability: capabilityForPathname("/growth")!,
  },
  {
    icon: Crown,
    label: "高管仪表盘",
    to: "/executive" as const,
    capability: capabilityForPathname("/executive")!,
  },
  {
    icon: Clock,
    label: "时间线",
    to: "/timeline" as const,
    capability: capabilityForPathname("/timeline")!,
  },
  {
    icon: BarChart3,
    label: "数据分析",
    to: "/analytics" as const,
    capability: capabilityForPathname("/analytics")!,
  },
  {
    icon: Users,
    label: "团队协作",
    to: "/team" as const,
    capability: capabilityForPathname("/team")!,
  },
  {
    icon: Settings,
    label: "设置中心",
    to: "/settings" as const,
    capability: capabilityForPathname("/settings")!,
  },
] satisfies ProductNavigationItem[];

const shortcuts = [
  { name: "最近文档", tag: "知识库", color: "bg-gold/80", to: "/knowledge" as const },
  { name: "CEO Agent", tag: "AI", color: "bg-chart-2/70", to: "/agents" as const },
  { name: "经营驾驶舱", tag: "数据", color: "bg-chart-1/70", to: "/analytics" as const },
  { name: "团队协作", tag: "协同", color: "bg-chart-3/70", to: "/team" as const },
];

export function Sidebar() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const { org } = useAuth();
  const { capabilities } = useProductCapabilities();
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem("mdos.sidebar.collapsed") === "1",
  );

  useEffect(() => {
    localStorage.setItem("mdos.sidebar.collapsed", collapsed ? "1" : "0");
  }, [collapsed]);

  const visibleNav = visibleNavigationItems(nav, capabilities);

  return (
    <aside
      className={cn(
        "relative flex h-full shrink-0 flex-col bg-sidebar text-sidebar-foreground border-r border-sidebar-border transition-[width] duration-300 ease-in-out",
        collapsed ? "w-[68px]" : "w-[260px]",
      )}
    >
      {/* Collapse toggle */}
      <button
        onClick={() => setCollapsed((c) => !c)}
        title={collapsed ? "展开侧边栏" : "收起侧边栏"}
        className="absolute -right-3 top-7 z-10 flex h-6 w-6 items-center justify-center rounded-full border border-sidebar-border bg-sidebar-accent text-sidebar-muted shadow-md transition hover:bg-sidebar-accent/70 hover:text-sidebar-foreground"
      >
        {collapsed ? (
          <ChevronsRight className="h-3.5 w-3.5" />
        ) : (
          <ChevronsLeft className="h-3.5 w-3.5" />
        )}
      </button>

      {/* Brand */}
      <div
        className={cn("flex items-center gap-3 px-5 pt-5 pb-4", collapsed && "justify-center px-0")}
      >
        <div className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[image:var(--gradient-gold)] shadow-elevated">
          <Sparkles className="h-4 w-4 text-gold-foreground" />
          <span className="absolute -bottom-0.5 -right-0.5 h-2 w-2 rounded-full bg-success ring-2 ring-sidebar pulse-dot" />
        </div>
        {!collapsed && (
          <div className="min-w-0">
            <div className="text-[15px] font-semibold tracking-tight leading-none">
              MDOS<span className="text-gold">.OS</span>
            </div>
            <div className="mt-1 text-[11px] text-sidebar-muted">企业 AI 决策操作系统</div>
          </div>
        )}
      </div>

      {/* Org switcher */}
      {collapsed ? (
        <button
          title={org?.name || "企业"}
          className="mx-auto mb-4 flex h-10 w-10 items-center justify-center rounded-lg border border-sidebar-border bg-sidebar-accent/40 hover:bg-sidebar-accent transition"
        >
          <Building2 className="h-4 w-4 text-gold" />
        </button>
      ) : (
        <button className="mx-3 mb-4 flex items-center gap-3 rounded-lg border border-sidebar-border bg-sidebar-accent/40 px-3 py-2.5 text-left hover:bg-sidebar-accent transition">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-sidebar-accent">
            <Building2 className="h-4 w-4 text-gold" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-medium truncate">{org?.name || "企业"}</div>
            <div className="text-[11px] text-sidebar-muted">
              {org?.plan || "free"} · {org?.max_users || 0} 成员上限
            </div>
          </div>
          <ChevronsUpDown className="h-3.5 w-3.5 text-sidebar-muted" />
        </button>
      )}

      {/* Nav */}
      <nav className="px-3 space-y-0.5">
        {visibleNav.map((item) => {
          const active = item.to === "/" ? pathname === "/" : pathname.startsWith(item.to);
          return (
            <Link
              key={item.to}
              to={item.to}
              title={collapsed ? item.label : undefined}
              className={cn(
                "flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] transition group",
                collapsed && "justify-center px-0",
                active
                  ? "bg-sidebar-accent text-sidebar-foreground shadow-[inset_0_0_0_1px_var(--sidebar-border)]"
                  : "text-sidebar-muted hover:bg-sidebar-accent/50 hover:text-sidebar-foreground",
              )}
            >
              <item.icon className={cn("h-4 w-4 shrink-0", active && "text-gold")} />
              {!collapsed && (
                <>
                  <span className="flex-1">{item.label}</span>
                  {active && <span className="h-1.5 w-1.5 rounded-full bg-gold" />}
                </>
              )}
            </Link>
          );
        })}
      </nav>

      {/* Shortcuts */}
      {!collapsed && (
        <>
          <div className="mt-6 px-5 flex items-center justify-between">
            <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-sidebar-muted">
              快捷入口
            </div>
            <span className="text-sidebar-muted text-[10px]">常用</span>
          </div>
          <div className="mt-2 px-3 space-y-0.5 overflow-y-auto flex-1">
            {shortcuts.map((s) => (
              <Link
                key={s.name}
                to={s.to}
                className="flex items-center gap-3 rounded-lg px-3 py-1.5 text-[12.5px] text-sidebar-muted hover:text-sidebar-foreground hover:bg-sidebar-accent/40 cursor-pointer"
              >
                <span className={cn("h-1.5 w-1.5 rounded-full", s.color)} />
                <span className="flex-1 truncate">{s.name}</span>
                <span className="text-[10px] tabular-nums">{s.tag}</span>
              </Link>
            ))}
          </div>
        </>
      )}

      {/* Storage */}
      {!collapsed && (
        <div className="m-3 rounded-lg border border-sidebar-border bg-sidebar-accent/30 p-3">
          <div className="flex items-center justify-between text-[11px] text-sidebar-muted">
            <span>企业存储</span>
            <span className="tabular-nums text-sidebar-foreground">
              0 / {(org?.max_storage_mb || 1024) / 1024} TB
            </span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-sidebar-border">
            <div className="h-full w-[0%] rounded-full bg-[image:var(--gradient-gold)]" />
          </div>
          <button className="mt-3 w-full text-[11px] font-medium text-gold hover:underline text-left">
            升级至 Business →
          </button>
        </div>
      )}
    </aside>
  );
}
