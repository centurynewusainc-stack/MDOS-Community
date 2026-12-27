import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import { settingsAPI, type AICapabilitySnapshot } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/AuthProvider";

type AICapabilityLoadState = "idle" | "loading" | "ready" | "unavailable";

interface AICapabilityContextValue {
  status: AICapabilityLoadState;
  capability: AICapabilitySnapshot | null;
  refresh: () => Promise<void>;
}

const AICapabilityContext = createContext<AICapabilityContextValue>({
  status: "idle",
  capability: null,
  refresh: async () => {},
});

export function AICapabilityProvider({ children }: { children: ReactNode }) {
  const { org, loading: authLoading } = useAuth();
  const [status, setStatus] = useState<AICapabilityLoadState>("idle");
  const [capability, setCapability] = useState<AICapabilitySnapshot | null>(null);

  const refresh = useCallback(async () => {
    if (!org?.id) return;
    setStatus("loading");
    try {
      setCapability(await settingsAPI.aiCapability(org.id));
      setStatus("ready");
    } catch {
      setStatus("unavailable");
    }
  }, [org?.id]);

  useEffect(() => {
    if (authLoading || !org?.id) {
      if (!authLoading) {
        setStatus("idle");
        setCapability(null);
      }
      return;
    }
    void refresh();
  }, [authLoading, org?.id, refresh]);

  return (
    <AICapabilityContext.Provider value={{ status, capability, refresh }}>
      {children}
    </AICapabilityContext.Provider>
  );
}

export const useAICapability = () => useContext(AICapabilityContext);
