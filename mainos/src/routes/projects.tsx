import { createFileRoute, useRouter } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { ProjectSidebar } from "@/components/projects/ProjectSidebar";
import { KanbanBoard } from "@/components/projects/KanbanBoard";
import { useAuth } from "@/lib/auth/AuthProvider";
import { projectAPI, orgAPI, type Project, type ProjectTask } from "@/lib/api/client";

export const Route = createFileRoute("/projects")({
  component: ProjectsPage,
  head: () => ({
    meta: [
      { title: "项目空间 · MDOS 企业 AI 决策操作系统" },
      {
        name: "description",
        content:
          "团队执行中枢：任务看板、状态泳道、负责人分配与项目健康度追踪，让战略落地为可执行的动作。",
      },
      { property: "og:title", content: "MDOS 项目空间 · 团队执行中枢" },
      {
        property: "og:description",
        content: "任务、OKR、看板与项目健康度，一处协同全企业执行力。",
      },
    ],
  }),
});

function ProjectsPage() {
  const { org, user, loading } = useAuth();
  const router = useRouter();
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [tasks, setTasks] = useState<ProjectTask[]>([]);
  const [members, setMembers] = useState<{ user_id: string; full_name: string }[]>([]);
  const [pageLoading, setPageLoading] = useState(true);

  const loadProjects = useCallback(async () => {
    if (!org) return [];
    try {
      const items = await projectAPI.list(org.id);
      setProjects(items);
      setActiveProjectId((cur) => {
        if (cur && items.some((p) => p.id === cur)) return cur;
        return items.length > 0 ? items[0].id : null;
      });
      setPageLoading(false);
      return items;
    } catch {
      setPageLoading(false);
      return [];
    }
  }, [org]);

  const loadTasks = useCallback(async () => {
    if (!org || !activeProjectId) return;
    const items = await projectAPI.tasks(org.id, activeProjectId);
    setTasks(items);
  }, [activeProjectId, org]);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.navigate({ to: "/login" });
      return;
    }
    if (!org) return;

    loadProjects();
    orgAPI
      .members(org.id)
      .then((ms) =>
        setMembers(
          ms
            .filter((m) => m.full_name)
            .map((m) => ({ user_id: m.user_id, full_name: m.full_name as string })),
        ),
      )
      .catch(console.error);
  }, [loadProjects, loading, org, router, user]);

  useEffect(() => {
    if (!org || !activeProjectId || loading) return;
    loadTasks();
  }, [activeProjectId, loadTasks, loading, org]);

  const handleSelectProject = async (projectId: string) => {
    if (!org) return;
    setActiveProjectId(projectId);
    const t = await projectAPI.tasks(org.id, projectId);
    setTasks(t);
  };

  const activeProject = projects.find((p) => p.id === activeProjectId) || null;

  if (loading || pageLoading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background text-muted-foreground">
        Loading...
      </div>
    );
  }

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex flex-1 min-h-0">
          <ProjectSidebar
            orgId={org?.id || ""}
            projects={projects}
            activeProjectId={activeProjectId}
            onSelect={handleSelectProject}
            onProjectsChanged={loadProjects}
          />
          <KanbanBoard
            orgId={org?.id || ""}
            project={activeProject}
            tasks={tasks}
            members={members}
            onTasksChanged={loadTasks}
            onProjectChanged={loadProjects}
          />
        </div>
      </div>
    </div>
  );
}
