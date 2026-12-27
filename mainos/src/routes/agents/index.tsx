import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import { agentAPI, settingsAPI, type Agent, type AIExecutionMode } from "@/lib/api/client";
import { startAgentConversation } from "./-agent-entry";
import { aiExecutionPresentation } from "@/components/os/AIPanel.logic";
import { cn } from "@/lib/utils";
import {
  Target,
  Wallet,
  LineChart,
  TrendingUp,
  FileText,
  Sparkles,
  Plus,
  MessageSquare,
  Settings,
  Zap,
  Brain,
  Shield,
  X,
} from "lucide-react";
import { toast } from "sonner";

export const Route = createFileRoute("/agents/")({
  component: AgentsPage,
  head: () => ({
    meta: [
      { title: "AI Agent 中心 · MDOS" },
      {
        name: "description",
        content:
          "企业智能体管理中心：CEO 战略、财务分析、市场情报、销售智能、合同分析等专业 Agent。",
      },
    ],
  }),
});

const iconMap: Record<string, any> = {
  strategy: Target,
  finance: Wallet,
  marketing: LineChart,
  sales: TrendingUp,
  legal: FileText,
  general: Sparkles,
};

const colorMap: Record<string, string> = {
  strategy: "bg-gold/12 text-gold",
  finance: "bg-chart-4/12 text-chart-4",
  marketing: "bg-chart-1/12 text-chart-1",
  sales: "bg-chart-2/12 text-chart-2",
  legal: "bg-chart-5/12 text-chart-5",
  general: "bg-chart-3/12 text-chart-3",
};

function AgentsPage() {
  const { org, permissions } = useAuth();
  const canManage = permissions?.can_manage !== false;
  const [agents, setAgents] = useState<Agent[]>([]);
  const [aiMode, setAIMode] = useState<AIExecutionMode | null>(null);
  const [loading, setLoading] = useState(true);
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [newAgentName, setNewAgentName] = useState("");
  const [newAgentDesc, setNewAgentDesc] = useState("");
  const [newAgentPrompt, setNewAgentPrompt] = useState("");
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (!org) return;
    Promise.all([agentAPI.list(org.id), settingsAPI.get(org.id)])
      .then(([agentList, organizationSettings]) => {
        setAgents(agentList);
        setAIMode(organizationSettings.ai_mode);
      })
      .catch(console.error)
      .finally(() => setLoading(false));
  }, [org]);

  const aiPresentation = aiExecutionPresentation(aiMode);

  const handleCreateAgent = async () => {
    if (!org || !newAgentName.trim()) return;
    setCreating(true);
    try {
      await agentAPI.create(org.id, {
        name: newAgentName.trim(),
        slug: newAgentName.trim().toLowerCase().replace(/\s+/g, "-"),
        system_prompt: newAgentPrompt || `你是${newAgentName}，一个专业的企业 AI 助手。`,
        description: newAgentDesc,
        category: "general",
        model: "deepseek-chat",
      });
      const updated = await agentAPI.list(org.id);
      setAgents(updated);
      setShowCreateDialog(false);
      setNewAgentName("");
      setNewAgentDesc("");
      setNewAgentPrompt("");
      toast.success("Agent 已创建");
    } catch {
      toast.error("创建失败");
    } finally {
      setCreating(false);
    }
  };

  const handleStartChat = async (agent: Agent) => {
    if (!org) return;
    try {
      const entry = await startAgentConversation(
        { create: (agentId) => agentAPI.startConversation(org.id, agentId) },
        agent.id,
      );
      window.location.assign(entry.target);
      toast.success(`已切换到 ${agent.name}`);
    } catch {
      toast.error("启动对话失败");
    }
  };

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <div className="text-sm text-muted-foreground">Loading...</div>
      </div>
    );
  }

  return (
    <>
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
                    Agent Center
                  </div>
                  <h1 className="mt-1 font-display text-[32px] leading-none tracking-tight">
                    AI 智能体中心
                  </h1>
                  <p className="mt-2 text-[14px] text-muted-foreground">
                    企业专属 AI Agent，覆盖战略、财务、市场、销售、法务等核心业务场景
                  </p>
                </div>
                {canManage && (
                  <button
                    onClick={() => setShowCreateDialog(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3.5 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90"
                  >
                    <Plus className="h-4 w-4" />
                    创建自定义 Agent
                  </button>
                )}
              </div>
            </div>

            {/* Agent Grid */}
            <div className="px-8 py-8">
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {agents.map((agent) => {
                  const Icon = iconMap[agent.category] || Sparkles;
                  const colorClass = colorMap[agent.category] || colorMap.general;

                  return (
                    <div
                      key={agent.id}
                      className="group relative rounded-xl border border-border bg-card p-5 shadow-card hover:border-border-strong transition"
                    >
                      <div className="flex items-start justify-between">
                        <div
                          className={cn(
                            "flex h-12 w-12 items-center justify-center rounded-xl",
                            colorClass,
                          )}
                        >
                          <Icon className="h-6 w-6" />
                        </div>
                        {agent.is_builtin && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-gold/10 px-2 py-0.5 text-[10px] font-medium text-gold">
                            <Zap className="h-3 w-3" />
                            内置
                          </span>
                        )}
                      </div>

                      <h3 className="mt-4 text-[16px] font-semibold text-foreground">
                        {agent.name}
                      </h3>
                      <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted-foreground line-clamp-2">
                        {agent.description}
                      </p>

                      <div className="mt-4 flex items-center justify-between pt-4 border-t border-border">
                        <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                          <Brain className="h-3.5 w-3.5" />
                          <span>{agent.model}</span>
                        </div>
                        <button
                          onClick={() => handleStartChat(agent)}
                          disabled={!aiPresentation.canSend}
                          title={aiPresentation.label}
                          className="inline-flex items-center gap-1 rounded-lg bg-surface-2 px-2.5 py-1.5 text-[11.5px] font-medium text-foreground transition hover:bg-surface disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          <MessageSquare className="h-3.5 w-3.5" />
                          {aiPresentation.canSend ? "开始对话" : aiPresentation.label}
                        </button>
                      </div>
                    </div>
                  );
                })}

                {canManage && (
                  <div
                    onClick={() => setShowCreateDialog(true)}
                    className="flex flex-col items-center justify-center rounded-xl border-2 border-dashed border-border bg-surface-2/40 p-8 text-center hover:border-border-strong transition cursor-pointer"
                  >
                    <div className="flex h-14 w-14 items-center justify-center rounded-full bg-gold/10">
                      <Plus className="h-7 w-7 text-gold" />
                    </div>
                    <h3 className="mt-4 text-[15px] font-semibold text-foreground">
                      创建自定义 Agent
                    </h3>
                    <p className="mt-1.5 text-[12px] text-muted-foreground">
                      基于企业知识训练专属 AI 智能体
                    </p>
                  </div>
                )}
              </div>
            </div>

            {/* Agent Capabilities */}
            <div className="px-8 pb-8">
              <div className="rounded-xl border border-border bg-card p-6">
                <h2 className="text-[18px] font-semibold text-foreground">Agent 能力矩阵</h2>
                <p className="mt-1 text-[12.5px] text-muted-foreground">
                  各 Agent 的核心能力与适用场景
                </p>

                <div className="mt-6 grid grid-cols-1 md:grid-cols-2 gap-4">
                  <CapabilityCard
                    icon={Target}
                    title="CEO 战略顾问"
                    capabilities={["SWOT 分析", "商业模式分析", "竞争分析", "战略规划", "决策支持"]}
                    color="gold"
                  />
                  <CapabilityCard
                    icon={Wallet}
                    title="财务分析师"
                    capabilities={[
                      "财务报告分析",
                      "成本分析",
                      "现金流预测",
                      "预算规划",
                      "风险评估",
                    ]}
                    color="chart-4"
                  />
                  <CapabilityCard
                    icon={LineChart}
                    title="市场情报员"
                    capabilities={["市场研究", "用户分析", "竞争情报", "趋势分析", "进入策略"]}
                    color="chart-1"
                  />
                  <CapabilityCard
                    icon={TrendingUp}
                    title="销售智能助手"
                    capabilities={["客户分析", "销售话术", "商机评估", "管道分析", "交易策略"]}
                    color="chart-2"
                  />
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
      {/* Create Agent Dialog */}
      {showCreateDialog && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
          <div className="w-full max-w-lg rounded-xl border border-border bg-card p-6 shadow-xl">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-[16px] font-semibold text-foreground">创建自定义 Agent</h3>
              <button
                onClick={() => setShowCreateDialog(false)}
                className="rounded-md p-1 hover:bg-muted"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-4">
              <div>
                <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                  Agent 名称
                </label>
                <input
                  value={newAgentName}
                  onChange={(e) => setNewAgentName(e.target.value)}
                  placeholder="例如：HR 助手"
                  className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-[13px] font-medium text-foreground">描述</label>
                <input
                  value={newAgentDesc}
                  onChange={(e) => setNewAgentDesc(e.target.value)}
                  placeholder="这个 Agent 的主要职责..."
                  className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-primary"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                  系统提示词
                </label>
                <textarea
                  value={newAgentPrompt}
                  onChange={(e) => setNewAgentPrompt(e.target.value)}
                  placeholder="定义 Agent 的行为和能力..."
                  rows={4}
                  className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-[13px] outline-none focus:border-primary resize-y"
                />
              </div>
              <div className="flex gap-2 pt-2">
                <button
                  onClick={() => setShowCreateDialog(false)}
                  className="flex-1 rounded-lg border border-border px-3 py-2 text-[13px] font-medium hover:bg-muted"
                >
                  取消
                </button>
                <button
                  onClick={handleCreateAgent}
                  disabled={!newAgentName.trim() || creating}
                  className="flex-1 rounded-lg bg-primary px-3 py-2 text-[13px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                >
                  {creating ? "创建中..." : "创建"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

function CapabilityCard({
  icon: Icon,
  title,
  capabilities,
  color,
}: {
  icon: any;
  title: string;
  capabilities: string[];
  color: string;
}) {
  return (
    <div className="rounded-lg border border-border bg-surface-2/40 p-4">
      <div className="flex items-center gap-2.5">
        <div
          className={cn("flex h-9 w-9 items-center justify-center rounded-lg", `bg-${color}/12`)}
        >
          <Icon className={cn("h-4.5 w-4.5", `text-${color}`)} />
        </div>
        <h3 className="text-[14px] font-semibold text-foreground">{title}</h3>
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {capabilities.map((cap) => (
          <span
            key={cap}
            className="inline-flex rounded-md border border-border bg-surface px-2 py-0.5 text-[11px] text-muted-foreground"
          >
            {cap}
          </span>
        ))}
      </div>
    </div>
  );
}
