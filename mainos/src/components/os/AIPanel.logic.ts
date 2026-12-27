import type { AIExecutionMode } from "@/lib/api/client";

export interface AgentReference {
  id: string;
}

export interface ConversationReference {
  id: string;
  agent_id?: string | null;
}

export interface ChatSendPayload {
  message: string;
  conversation_id?: string;
  agent_id?: string;
  analysis_mode?: "answer" | "research";
}

export function conversationIdFromSearch(search: string): string | null {
  const value = new URLSearchParams(search).get("conversation")?.trim();
  return value || null;
}

export function aiExecutionPresentation(mode: AIExecutionMode | null | undefined): {
  label: string;
  canSend: boolean;
} {
  switch (mode) {
    case "disabled":
      return { label: "AI 已禁用 · 知识库搜索仍可使用", canSend: false };
    case "local":
      return { label: "本地 AI · 内容不经 MDOS 云端", canSend: true };
    case "mdos_cloud":
      return { label: "MDOS AI 云端 · 回答附带知识引用", canSend: true };
    default:
      return { label: "AI 状态不可用", canSend: false };
  }
}

export function selectedAgentForConversation<Agent extends AgentReference>(
  agents: readonly Agent[],
  conversation: ConversationReference | null,
): Agent | null {
  if (!conversation) return agents[0] ?? null;
  if (!conversation.agent_id) return null;
  return agents.find((agent) => agent.id === conversation.agent_id) ?? null;
}

export function buildChatSendPayload(
  message: string,
  conversationId: string | null,
  selectedAgentId: string | null,
  analysisMode: "answer" | "research" = "answer",
): ChatSendPayload {
  const mode = analysisMode === "research" ? { analysis_mode: "research" as const } : {};
  if (conversationId) {
    return { message, conversation_id: conversationId, ...mode };
  }
  return selectedAgentId ? { message, agent_id: selectedAgentId, ...mode } : { message, ...mode };
}
