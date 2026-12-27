export interface AgentConversationAPI {
  create: (agentId: string) => Promise<{ id: string }>;
}

export async function startAgentConversation(
  api: AgentConversationAPI,
  agentId: string,
): Promise<{ target: string; sentMessages: 0 }> {
  const conversation = await api.create(agentId);
  return {
    target: `/?conversation=${encodeURIComponent(conversation.id)}`,
    sentMessages: 0,
  };
}
