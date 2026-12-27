import { useState, useEffect, useRef } from "react";
import { useRouter } from "@tanstack/react-router";
import { documentNavigation } from "@/lib/document-navigation";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  chatAPI,
  agentAPI,
  settingsAPI,
  type Agent,
  type AIExecutionMode,
  type Message as ApiMessage,
} from "@/lib/api/client";
import { cn } from "@/lib/utils";
import {
  Sparkles,
  Paperclip,
  ArrowUp,
  FileText,
  Zap,
  Target,
  Wallet,
  ChevronDown,
  ExternalLink,
  Send,
  Bot,
  Search,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { Markdown } from "@/components/ui/Markdown";
import {
  aiExecutionPresentation,
  buildChatSendPayload,
  conversationIdFromSearch,
  selectedAgentForConversation,
} from "./AIPanel.logic";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources?: {
    citation_id: string;
    document_id: string;
    document_title: string;
    chunk_index: number;
    chunk_id?: string | null;
    index_generation?: string | null;
    chunk_heading: string;
    heading_path?: string[];
    chunk_content: string;
    line_start?: number | null;
    line_end?: number | null;
    parser_name?: string | null;
    parser_version?: string | null;
    embedding_provider?: string | null;
    embedding_model?: string | null;
    relevance_score: number;
  }[];
  time: string;
}

const quickActions = [
  { icon: Target, label: "分析公司最大风险" },
  { icon: Wallet, label: "生成 Q3 现金流预测" },
  { icon: FileText, label: "总结本季战略执行" },
  { icon: Zap, label: "起草董事会汇报" },
];

export function AIPanel() {
  const router = useRouter();
  const { org, user } = useAuth();
  const [agents, setAgents] = useState<Agent[]>([]);
  const [selectedAgent, setSelectedAgent] = useState<Agent | null>(null);
  const [showAgentMenu, setShowAgentMenu] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [aiMode, setAIMode] = useState<AIExecutionMode | null>(null);
  const [analysisMode, setAnalysisMode] = useState<"answer" | "research">("answer");
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const aiPresentation = aiExecutionPresentation(aiMode);

  useEffect(() => {
    if (!org) return;
    setAIMode(null);
    Promise.all([agentAPI.list(org.id), chatAPI.conversations(org.id), settingsAPI.get(org.id)])
      .then(([agentList, convs, organizationSettings]) => {
        setAIMode(organizationSettings.ai_mode);
        setAgents(agentList);
        const requestedConversationId =
          typeof window === "undefined" ? null : conversationIdFromSearch(window.location.search);
        const recentConversation = requestedConversationId
          ? (convs.find((conversation) => conversation.id === requestedConversationId) ?? null)
          : (convs[0] ?? null);
        setSelectedAgent(selectedAgentForConversation(agentList, recentConversation));
        setConversationId(recentConversation?.id ?? null);
        if (recentConversation) {
          return chatAPI.messages(org.id, recentConversation.id);
        }
        return [];
      })
      .then((msgs) => {
        if (msgs) {
          setMessages(
            msgs.map((m) => ({
              id: m.id,
              role: m.role as "user" | "assistant",
              content: m.content,
              sources: m.sources,
              time: new Date(m.created_at).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              }),
            })),
          );
        }
      })
      .catch((error) => {
        setAIMode(null);
        console.error(error);
      })
      .finally(() => setLoading(false));
  }, [org]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const sendMessage = async (text: string) => {
    if (!text.trim() || !org || sending || !aiPresentation.canSend) return;
    setSending(true);

    const userMsg: ChatMessage = {
      id: Date.now().toString(),
      role: "user",
      content: text,
      time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");

    try {
      const res = await chatAPI.send(
        org.id,
        buildChatSendPayload(text, conversationId, selectedAgent?.id ?? null, analysisMode),
      );

      if (!conversationId) setConversationId(res.conversation_id);

      const assistantMsg: ChatMessage = {
        id: res.message_id,
        role: "assistant",
        content: res.content,
        sources: res.sources,
        time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch {
      const errorMessage =
        analysisMode === "research"
          ? "深度研究失败，请检查资料范围或 AI 配置"
          : "AI 回复失败，请检查 API 配置";
      toast.error(errorMessage);
      setMessages((prev) => [
        ...prev,
        {
          id: (Date.now() + 1).toString(),
          role: "assistant",
          content:
            analysisMode === "research"
              ? "深度研究未能生成经过证据校验的报告。请缩小问题范围，或先补充相关文档。"
              : "抱歉，AI 服务暂时不可用。请确认已在设置中配置可用的 AI。",
          time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
        },
      ]);
    } finally {
      setSending(false);
    }
  };

  const handleQuickAction = (label: string) => {
    sendMessage(label);
  };

  const handleSourceClick = (docId: string, position?: string) => {
    router.navigate(documentNavigation(docId, position));
  };

  if (loading) {
    return (
      <aside className="flex h-full w-[380px] shrink-0 flex-col border-l border-border bg-surface items-center justify-center">
        <div className="text-sm text-muted-foreground">Loading AI Panel...</div>
      </aside>
    );
  }

  return (
    <aside className="flex h-full w-[380px] shrink-0 flex-col border-l border-border bg-surface">
      {/* Header */}
      <div className="flex items-center gap-3 border-b border-border px-5 py-3.5">
        <div className="relative flex h-8 w-8 items-center justify-center rounded-lg bg-[image:var(--gradient-executive)]">
          <Sparkles className="h-4 w-4 text-gold" />
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <div className="text-[13.5px] font-semibold">
              {selectedAgent?.name || "AI Assistant"}
            </div>
            <span
              className={cn(
                "inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px]",
                aiPresentation.canSend ? "bg-success/10 text-success" : "bg-danger/10 text-danger",
              )}
            >
              <span
                className={cn(
                  "h-1 w-1 rounded-full",
                  aiPresentation.canSend ? "bg-success pulse-dot" : "bg-danger",
                )}
              />
              {aiPresentation.canSend ? "在线" : "不可用"}
            </span>
          </div>
          <div className="text-[11px] text-muted-foreground">已接入 {org?.name || ""} 知识库</div>
        </div>
        <div className="relative">
          <button
            onClick={() => setShowAgentMenu(!showAgentMenu)}
            className="text-[11px] text-muted-foreground hover:text-foreground border border-border rounded-md px-2 py-1 flex items-center gap-1"
          >
            切换 Agent
            <ChevronDown className="h-3 w-3" />
          </button>
          {showAgentMenu && (
            <div className="absolute right-0 top-full mt-1 w-48 rounded-lg border border-border bg-card shadow-lg z-50 overflow-hidden">
              {agents.map((agent) => (
                <button
                  key={agent.id}
                  onClick={() => {
                    setSelectedAgent(agent);
                    setShowAgentMenu(false);
                    setConversationId(null);
                    setMessages([]);
                  }}
                  className={cn(
                    "w-full text-left px-3 py-2 text-[12.5px] hover:bg-muted transition",
                    selectedAgent?.id === agent.id ? "bg-muted font-medium" : "",
                  )}
                >
                  {agent.name}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Messages */}
      <div className="flex-1 overflow-y-auto px-5 py-5 space-y-5">
        {messages.length === 0 && (
          <div className="text-center py-8">
            <Bot className="h-10 w-10 text-muted-foreground/40 mx-auto mb-3" />
            <div className="text-[13px] text-muted-foreground">
              向 {selectedAgent?.name || "AI"} 提问，或选择下方快捷指令
            </div>
          </div>
        )}

        {messages.map((msg) =>
          msg.role === "user" ? (
            <div key={msg.id} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl rounded-br-md bg-primary text-primary-foreground px-3.5 py-2.5 text-[13px] leading-relaxed shadow-card">
                {msg.content}
                <div className="mt-1 text-[10px] text-primary-foreground/60 text-right">
                  {msg.time}
                </div>
              </div>
            </div>
          ) : (
            <AssistantMessage key={msg.id} msg={msg} onSourceClick={handleSourceClick} />
          ),
        )}

        {sending && (
          <div className="flex gap-2.5">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[image:var(--gradient-executive)]">
              <Sparkles className="h-3.5 w-3.5 text-gold" />
            </div>
            <div className="rounded-2xl rounded-tl-md border border-border bg-card px-4 py-3">
              <div className="flex gap-1">
                <div
                  className="w-2 h-2 bg-muted-foreground/40 rounded-full animate-bounce"
                  style={{ animationDelay: "0ms" }}
                />
                <div
                  className="w-2 h-2 bg-muted-foreground/40 rounded-full animate-bounce"
                  style={{ animationDelay: "150ms" }}
                />
                <div
                  className="w-2 h-2 bg-muted-foreground/40 rounded-full animate-bounce"
                  style={{ animationDelay: "300ms" }}
                />
              </div>
            </div>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Quick actions */}
      {messages.length === 0 && (
        <div className="px-5 pb-3">
          <div className="mb-2 text-[10.5px] text-muted-foreground">建议指令</div>
          <div className="flex flex-wrap gap-1.5">
            {quickActions.map((q) => (
              <button
                key={q.label}
                onClick={() => handleQuickAction(q.label)}
                disabled={!aiPresentation.canSend || sending}
                className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-2 px-2.5 py-1 text-[11.5px] text-foreground hover:border-border-strong hover:bg-surface transition disabled:cursor-not-allowed disabled:opacity-50"
              >
                <q.icon className="h-3 w-3 text-gold" />
                {q.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Composer */}
      <div className="border-t border-border p-3">
        <div className="mb-2 flex items-center justify-between gap-2">
          <div className="inline-flex rounded-lg border border-border bg-surface-2 p-0.5">
            <button
              type="button"
              aria-pressed={analysisMode === "answer"}
              onClick={() => setAnalysisMode("answer")}
              disabled={sending}
              className={cn(
                "rounded-md px-2.5 py-1 text-[11px] transition",
                analysisMode === "answer"
                  ? "bg-card font-medium text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              快速问答
            </button>
            <button
              type="button"
              aria-pressed={analysisMode === "research"}
              onClick={() => setAnalysisMode("research")}
              disabled={sending}
              className={cn(
                "inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] transition",
                analysisMode === "research"
                  ? "bg-card font-medium text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Search className="h-3 w-3" /> 深度研究
            </button>
          </div>
          <span className="text-right text-[10px] text-muted-foreground">
            {analysisMode === "research" ? "仅检索已授权的内部资料" : "单轮检索与回答"}
          </span>
        </div>
        <div className="rounded-xl border border-border bg-surface-2 focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/20 transition">
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendMessage(input);
              }
            }}
            rows={2}
            placeholder={
              aiPresentation.canSend
                ? analysisMode === "research"
                  ? "输入需要基于内部资料研究的问题…"
                  : "向 AI 提问，或粘贴一份文档…"
                : aiPresentation.label
            }
            className="block w-full resize-none bg-transparent px-3 pt-3 pb-1 text-[13px] outline-none placeholder:text-muted-foreground"
            disabled={sending || !aiPresentation.canSend}
          />
          <div className="flex items-center justify-between px-2 pb-2">
            <div className="flex items-center gap-1">
              <span className="ml-1 text-[10.5px] text-muted-foreground">
                上下文：{selectedAgent?.name || "全公司知识"}
              </span>
            </div>
            <button
              onClick={() => sendMessage(input)}
              disabled={sending || !input.trim() || !aiPresentation.canSend}
              className="inline-flex items-center gap-1 rounded-lg bg-primary px-2.5 py-1.5 text-[12px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              发送 <ArrowUp className="h-3 w-3" />
            </button>
          </div>
        </div>
        <div className="mt-2 text-center text-[10px] text-muted-foreground">
          {aiPresentation.label}
        </div>
      </div>
    </aside>
  );
}

function AssistantMessage({
  msg,
  onSourceClick,
}: {
  msg: ChatMessage;
  onSourceClick: (docId: string, position?: string) => void;
}) {
  const [expandedSources, setExpandedSources] = useState(false);

  return (
    <div className="flex gap-2.5">
      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[image:var(--gradient-executive)]">
        <Sparkles className="h-3.5 w-3.5 text-gold" />
      </div>
      <div className="flex-1 min-w-0">
        <div className="text-[11px] text-muted-foreground mb-1">AI · {msg.time}</div>
        <div className="rounded-2xl rounded-tl-md border border-border bg-card p-3.5 text-[13px] leading-relaxed shadow-card">
          <Markdown content={msg.content} compact />

          {msg.sources && msg.sources.length > 0 && (
            <div className="mt-4 pt-3 border-t border-border">
              <button
                onClick={() => setExpandedSources(!expandedSources)}
                className="text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground mb-1.5 flex items-center gap-1 hover:text-foreground"
              >
                引用来源 ({msg.sources.length})
                <ChevronDown
                  className={cn("h-3 w-3 transition", expandedSources && "rotate-180")}
                />
              </button>
              {expandedSources && (
                <div className="space-y-1.5 mt-2">
                  {msg.sources.map((source, idx) => (
                    <button
                      key={idx}
                      onClick={() =>
                        onSourceClick(
                          source.document_id,
                          source.line_start ? `L${source.line_start}` : source.chunk_heading,
                        )
                      }
                      className="w-full flex items-start gap-2 rounded-md border border-border bg-surface-2 px-2 py-1.5 text-left hover:bg-surface transition group"
                    >
                      <FileText className="h-3.5 w-3.5 text-muted-foreground mt-0.5 shrink-0" />
                      <div className="flex-1 min-w-0">
                        <div className="text-[11.5px] font-medium text-foreground truncate group-hover:text-gold transition">
                          [{source.citation_id}] {source.document_title}
                        </div>
                        {source.chunk_heading && (
                          <div className="text-[10px] text-muted-foreground truncate">
                            § {source.chunk_heading}
                          </div>
                        )}
                        {source.line_start && (
                          <div className="text-[10px] text-muted-foreground">
                            行 {source.line_start}
                            {source.line_end && source.line_end !== source.line_start
                              ? `–${source.line_end}`
                              : ""}
                          </div>
                        )}
                        {(source.parser_name || source.embedding_model) && (
                          <div className="text-[9px] text-muted-foreground/80 truncate">
                            {source.parser_name && `解析 ${source.parser_name}`}
                            {source.parser_version && ` ${source.parser_version}`}
                            {source.parser_name && source.embedding_model && " · "}
                            {source.embedding_model && `索引 ${source.embedding_model}`}
                          </div>
                        )}
                        <div className="text-[10px] text-muted-foreground line-clamp-1 mt-0.5">
                          {source.chunk_content}
                        </div>
                      </div>
                      <ExternalLink className="h-3 w-3 text-muted-foreground opacity-0 group-hover:opacity-100 transition shrink-0" />
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
