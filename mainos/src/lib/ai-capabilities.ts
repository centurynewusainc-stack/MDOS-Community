import type { AICapabilitySnapshot } from "./api/client";

export type AICapabilityTone = "ready" | "disabled" | "unavailable";

export interface AICapabilityPresentation {
  label: string;
  tone: AICapabilityTone;
  actionLabel: string | null;
  actionTarget: string | null;
}

export function presentAICapability(snapshot: AICapabilitySnapshot): AICapabilityPresentation {
  if (snapshot.executable) {
    return {
      label: snapshot.mode === "local" ? "本地模型可用" : "MDOS AI 套餐可用",
      tone: "ready",
      actionLabel: null,
      actionTarget: null,
    };
  }
  if (snapshot.recovery_action === "open_ai_settings") {
    return {
      label: snapshot.reason === "ai_disabled" ? "AI 已禁用" : "AI 尚未配置",
      tone: "disabled",
      actionLabel: "配置 AI",
      actionTarget: "/settings?section=api",
    };
  }
  return {
    label: snapshot.reason === "local_ai_unavailable" ? "本地模型暂时不可用" : "AI 服务暂时不可用",
    tone: "unavailable",
    actionLabel: "重新检测",
    actionTarget: null,
  };
}
