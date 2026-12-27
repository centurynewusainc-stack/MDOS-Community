import { createFileRoute, useRouter } from "@tanstack/react-router";
import { documentNavigation } from "@/lib/document-navigation";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import { searchAPI, type SearchResult } from "@/lib/api/client";
import { Markdown } from "@/components/ui/Markdown";
import {
  FileText,
  Bot,
  Users,
  FolderKanban,
  CheckSquare,
  Search as SearchIcon,
  Sparkles,
  ArrowRight,
} from "lucide-react";

export const Route = createFileRoute("/search")({
  component: SearchPage,
});

function SearchPage() {
  const { org } = useAuth();
  const router = useRouter();
  const { q } = Route.useSearch() as { q?: string };
  const [result, setResult] = useState<SearchResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"all" | "documents" | "projects" | "tasks" | "agents" | "members">(
    "all",
  );

  useEffect(() => {
    if (!org || !q) {
      setLoading(false);
      setResult(null);
      return;
    }
    setLoading(true);
    searchAPI
      .search(org.id, q)
      .then(setResult)
      .finally(() => setLoading(false));
  }, [org, q]);

  const openDoc = (id: string) => {
    router.navigate(documentNavigation(id));
  };

  const counts = result
    ? {
        documents: result.documents.length,
        projects: result.projects.length,
        tasks: result.tasks.length,
        agents: result.agents.length,
        members: result.members.length,
      }
    : { documents: 0, projects: 0, tasks: 0, agents: 0, members: 0 };

  const total = counts.documents + counts.projects + counts.tasks + counts.agents + counts.members;

  const showAll = tab === "all";
  const isEmpty = !loading && result !== null && total === 0;

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto px-8 py-8">
          <div className="mb-6">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
              Global Search
            </div>
            <h1 className="mt-1 font-display text-[32px] leading-none tracking-tight">搜索结果</h1>
            <p className="mt-2 text-[14px] text-muted-foreground">
              关键词：<span className="text-foreground font-medium">{q || "-"}</span>
              {result && <span className="ml-2">· 共 {total} 条结果</span>}
            </p>
          </div>

          {loading ? (
            <div className="text-muted-foreground">搜索中...</div>
          ) : !result ? (
            <div className="text-muted-foreground">请输入关键词</div>
          ) : isEmpty ? (
            <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-border py-20 text-muted-foreground">
              <SearchIcon className="h-10 w-10" />
              <span className="text-[13px]">未找到与「{q}」相关的结果</span>
              <span className="text-[11.5px]">试试其他关键词，或直接在知识库中浏览</span>
              <button
                onClick={() => router.navigate({ to: "/knowledge" })}
                className="mt-2 rounded-lg bg-primary px-4 py-2 text-[12.5px] font-medium text-primary-foreground hover:opacity-90"
              >
                前往知识库
              </button>
            </div>
          ) : (
            <>
              <div className="mb-4 flex items-center gap-1.5 rounded-lg border border-border bg-surface p-0.5 text-[12px] w-fit">
                <TabBtn active={showAll} onClick={() => setTab("all")} label={`全部 ${total}`} />
                <TabBtn
                  active={tab === "documents"}
                  onClick={() => setTab("documents")}
                  label={`文档 ${counts.documents}`}
                />
                <TabBtn
                  active={tab === "projects"}
                  onClick={() => setTab("projects")}
                  label={`项目 ${counts.projects}`}
                />
                <TabBtn
                  active={tab === "tasks"}
                  onClick={() => setTab("tasks")}
                  label={`任务 ${counts.tasks}`}
                />
                <TabBtn
                  active={tab === "agents"}
                  onClick={() => setTab("agents")}
                  label={`智能体 ${counts.agents}`}
                />
                <TabBtn
                  active={tab === "members"}
                  onClick={() => setTab("members")}
                  label={`成员 ${counts.members}`}
                />
              </div>

              <div className="space-y-6">
                {(showAll || tab === "documents") && (
                  <Section
                    title="文档"
                    icon={FileText}
                    empty="无文档结果"
                    items={result.documents.map((d) => ({
                      key: d.id,
                      title: d.title,
                      subtitle: d.summary || d.category || d.type,
                      badge:
                        d.score !== undefined ? `匹配度 ${Math.round(d.score * 100)}%` : undefined,
                      onClick: () => openDoc(d.id),
                    }))}
                  />
                )}
                {(showAll || tab === "projects") && (
                  <Section
                    title="项目"
                    icon={FolderKanban}
                    empty="无项目结果"
                    items={result.projects.map((p) => ({
                      key: p.id,
                      title: `${p.code} · ${p.name}`,
                      subtitle: `${p.health} · ${p.progress}% 进度`,
                      onClick: () => router.navigate({ to: "/projects" }),
                    }))}
                  />
                )}
                {(showAll || tab === "tasks") && (
                  <Section
                    title="任务"
                    icon={CheckSquare}
                    empty="无任务结果"
                    items={result.tasks.map((t) => ({
                      key: t.id,
                      title: t.title,
                      subtitle: `${t.priority} · ${t.status}`,
                      onClick: () => router.navigate({ to: "/projects" }),
                    }))}
                  />
                )}
                {(showAll || tab === "agents") && (
                  <Section
                    title="智能体"
                    icon={Bot}
                    empty="无智能体结果"
                    items={result.agents.map((a) => ({
                      key: a.id,
                      title: a.name,
                      subtitle: a.description || a.category,
                      onClick: () => router.navigate({ to: "/agents" }),
                    }))}
                  />
                )}
                {(showAll || tab === "members") && (
                  <Section
                    title="成员"
                    icon={Users}
                    empty="无成员结果"
                    items={result.members.map((m) => ({
                      key: m.id,
                      title: m.name,
                      subtitle: m.position || m.email,
                      onClick: () => router.navigate({ to: "/team" }),
                    }))}
                  />
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function TabBtn({
  active,
  onClick,
  label,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      onClick={onClick}
      className={
        active
          ? "rounded-md bg-primary px-3 py-1 font-medium text-primary-foreground"
          : "rounded-md px-3 py-1 font-medium text-muted-foreground hover:text-foreground"
      }
    >
      {label}
    </button>
  );
}

function Section({
  title,
  icon: Icon,
  empty,
  items,
}: {
  title: string;
  icon: any;
  empty: string;
  items: { key: string; title: string; subtitle: string; badge?: string; onClick: () => void }[];
}) {
  return (
    <div className="rounded-xl border border-border bg-card shadow-card">
      <div className="flex items-center gap-2 border-b border-border px-5 py-4">
        <Icon className="h-4 w-4 text-gold" />
        <h2 className="text-[16px] font-semibold text-foreground">{title}</h2>
        <span className="text-[12px] text-muted-foreground">{items.length}</span>
      </div>
      <div className="divide-y divide-border">
        {items.length === 0 ? (
          <div className="px-5 py-4 text-[13px] text-muted-foreground">{empty}</div>
        ) : (
          items.map((item) => (
            <button
              key={item.key}
              onClick={item.onClick}
              className="w-full px-5 py-3 text-left hover:bg-surface-2/50 transition group"
            >
              <div className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="text-[13px] font-medium text-foreground group-hover:text-gold transition">
                      {item.title}
                    </span>
                    {item.badge && (
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-gold/10 px-1.5 py-0.5 text-[10px] font-medium text-gold">
                        <Sparkles className="h-2.5 w-2.5" />
                        {item.badge}
                      </span>
                    )}
                  </div>
                  <Markdown content={item.subtitle} compact />
                </div>
                <ArrowRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100 transition" />
              </div>
            </button>
          ))
        )}
      </div>
    </div>
  );
}
