import { useCallback, useEffect, useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Loader2, RefreshCw } from "lucide-react";

import { clearDesktopAPI, configureDesktopAPI } from "@/lib/api/client";
import {
  bootstrapDesktopRuntime,
  DESKTOP_REBOOTSTRAP_EVENT,
  isDesktopBuild,
  loadDesktopRuntimeStatus,
  sanitizeDesktopRuntimeError,
  sanitizeDesktopRuntimeHint,
  type DesktopBootstrap,
  type DesktopRuntimeStatus,
} from "./runtime";

type BoundaryProps = {
  children: ReactNode;
  bootstrap?: () => Promise<DesktopBootstrap>;
  loadStatus?: () => Promise<DesktopRuntimeStatus>;
  startupRetryDelayMs?: number;
};

const STARTUP_RETRY_LIMIT = 140;

const componentLabels: Record<string, string> = {
  app: "本地服务",
  schema: "数据库版本",
  postgres: "PostgreSQL",
  postgresql: "PostgreSQL",
  database: "PostgreSQL",
  redis: "Redis",
  qdrant: "Qdrant",
  registry: "文档目录授权",
  root_registry: "文档目录授权",
  local_agent: "本地索引服务",
  bridge: "macOS 数据桥",
  swift_bridge: "macOS 数据桥",
};

export function DesktopRuntimeBoundary({
  children,
  bootstrap = bootstrapDesktopRuntime,
  loadStatus = loadDesktopRuntimeStatus,
  startupRetryDelayMs = 250,
}: BoundaryProps) {
  const [phase, setPhase] = useState<"booting" | "ready" | "error">("booting");
  const [message, setMessage] = useState("");
  const [runtimeStatus, setRuntimeStatus] = useState<DesktopRuntimeStatus | null>(null);

  const start = useCallback(async () => {
    setPhase("booting");
    setMessage("");
    setRuntimeStatus(null);
    clearDesktopAPI();
    for (let attempt = 0; attempt < STARTUP_RETRY_LIMIT; attempt += 1) {
      try {
        const result = await bootstrap();
        configureDesktopAPI(result.apiBaseUrl, result.accessToken);
        setPhase("ready");
        return;
      } catch (error) {
        let status: DesktopRuntimeStatus | null = null;
        try {
          status = await loadStatus();
        } catch {
          status = null;
        }
        if (status?.status === "starting" && attempt < STARTUP_RETRY_LIMIT - 1) {
          await new Promise((resolve) => setTimeout(resolve, startupRetryDelayMs));
          continue;
        }
        setMessage(sanitizeDesktopRuntimeError(error));
        setRuntimeStatus(status);
        setPhase("error");
        return;
      }
    }
  }, [bootstrap, loadStatus, startupRetryDelayMs]);

  useEffect(() => {
    void start();
  }, [start]);

  useEffect(() => {
    const handleRebootstrap = () => void start();
    window.addEventListener(DESKTOP_REBOOTSTRAP_EVENT, handleRebootstrap);
    return () => window.removeEventListener(DESKTOP_REBOOTSTRAP_EVENT, handleRebootstrap);
  }, [start]);

  if (phase === "ready") return children;

  if (phase === "booting") {
    return (
      <main className="flex min-h-screen items-center justify-center bg-background px-6">
        <div className="text-center">
          <Loader2 className="mx-auto h-7 w-7 animate-spin text-gold" aria-hidden="true" />
          <h1 className="mt-4 text-lg font-semibold text-foreground">正在进入本地工作区</h1>
          <p className="mt-1 text-sm text-muted-foreground">正在启动受保护的本地服务与文档索引。</p>
        </div>
      </main>
    );
  }

  const components = Object.entries(runtimeStatus?.components ?? {});
  return (
    <main className="flex min-h-screen items-center justify-center bg-background px-6 py-10">
      <section className="w-full max-w-xl rounded-2xl border border-border bg-surface p-6 shadow-sm">
        <div className="flex items-start gap-3">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-warning" aria-hidden="true" />
          <div>
            <h1 className="text-lg font-semibold text-foreground">本地运行环境尚未就绪</h1>
            <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{message}</p>
          </div>
        </div>

        {components.length > 0 && (
          <div className="mt-5 divide-y divide-border rounded-xl border border-border">
            {components.map(([key, component]) => (
              <div key={key} className="flex gap-3 px-4 py-3">
                {component.status === "ready" ? (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                ) : (
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
                )}
                <div className="min-w-0">
                  <div className="text-sm font-medium text-foreground">
                    {componentLabels[key] ?? "本地组件"}
                  </div>
                  <div className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                    {sanitizeDesktopRuntimeHint(component.hint)}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}

        <button
          type="button"
          onClick={() => void start()}
          className="mt-5 inline-flex h-10 items-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground hover:opacity-90"
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          重试
        </button>
      </section>
    </main>
  );
}

export function DesktopRuntimeProvider({ children }: { children: ReactNode }) {
  if (!isDesktopBuild()) return children;
  return <DesktopRuntimeBoundary>{children}</DesktopRuntimeBoundary>;
}
