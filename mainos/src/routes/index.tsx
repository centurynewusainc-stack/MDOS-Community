import { createFileRoute, useRouter } from "@tanstack/react-router";
import { useEffect } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { Cockpit } from "@/components/os/Cockpit";
import { AIPanel } from "@/components/os/AIPanel";
import { useAuth } from "@/lib/auth/AuthProvider";

export const Route = createFileRoute("/")({
  component: Index,
  head: () => ({
    meta: [
      { title: "驾驶舱 · MDOS 企业 AI 决策操作系统" },
      {
        name: "description",
        content: "CEO 决策中心：AI 洞察、关键指标、待决策事项与全域知识调用，一屏掌握企业全局。",
      },
      { property: "og:title", content: "MDOS 驾驶舱 · CEO 决策中心" },
      {
        property: "og:description",
        content: "让企业战略、财务、市场、客户经验沉淀为可调用的 AI 智能。",
      },
    ],
  }),
});

function Index() {
  const { user, org, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.navigate({ to: "/login" });
    }
  }, [loading, router, user]);

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <div className="text-sm text-muted-foreground">Loading...</div>
      </div>
    );
  }

  if (!user || !org) {
    return null;
  }

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex flex-1 min-h-0">
          <Cockpit />
          <AIPanel />
        </div>
      </div>
    </div>
  );
}
