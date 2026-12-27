export type DesktopBootstrap = {
  apiBaseUrl: string;
  accessToken: string;
  workspaceKind: "local";
};

export type DesktopRuntimeComponent = {
  status: "ready" | "unavailable" | "mismatch" | "disabled";
  hint: string;
};

export type DesktopRuntimeStatus = {
  status: "starting" | "ready" | "not_ready";
  components: Record<string, DesktopRuntimeComponent>;
};

export type DesktopInvoke = (command: string, args?: Record<string, unknown>) => Promise<unknown>;

export function isDesktopBuild(): boolean {
  return import.meta.env?.VITE_MDOS_DESKTOP === "true";
}

export function validateDesktopApiBase(value: unknown): string {
  if (typeof value !== "string") throw new Error("desktop_api_base_invalid");
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error("desktop_api_base_invalid");
  }

  const port = Number(url.port);
  if (
    url.protocol !== "http:" ||
    url.hostname !== "127.0.0.1" ||
    !url.port ||
    !Number.isInteger(port) ||
    port < 1 ||
    port > 65535 ||
    url.pathname !== "/" ||
    url.search ||
    url.hash ||
    url.username ||
    url.password
  ) {
    throw new Error("desktop_api_base_invalid");
  }
  return url.origin;
}

function validateBootstrap(value: unknown): DesktopBootstrap {
  if (!value || typeof value !== "object") throw new Error("desktop_bootstrap_invalid");
  const record = value as Record<string, unknown>;
  const accessToken = record.accessToken;
  const workspaceKind = record.workspaceKind;
  if (typeof accessToken !== "string" || accessToken.length < 1 || workspaceKind !== "local") {
    throw new Error("desktop_bootstrap_invalid");
  }
  return {
    apiBaseUrl: validateDesktopApiBase(record.apiBaseUrl),
    accessToken,
    workspaceKind,
  };
}

async function nativeInvoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (import.meta.env.VITE_MDOS_DESKTOP !== "true") {
    throw new Error("desktop_runtime_unavailable");
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(command, args);
}

export async function invokeDesktopCommand<T>(
  command: string,
  args?: Record<string, unknown>,
): Promise<T> {
  return nativeInvoke<T>(command, args);
}

export async function bootstrapDesktopRuntime(
  invoke: DesktopInvoke = nativeInvoke,
): Promise<DesktopBootstrap> {
  return validateBootstrap(await invoke("desktop_bootstrap"));
}

export async function loadDesktopRuntimeStatus(
  invoke: DesktopInvoke = nativeInvoke,
): Promise<DesktopRuntimeStatus> {
  const result = await invoke("desktop_runtime_status");
  if (!result || typeof result !== "object") {
    return { status: "not_ready", components: {} };
  }
  const record = result as Record<string, unknown>;
  const components =
    record.components && typeof record.components === "object"
      ? (record.components as Record<string, DesktopRuntimeComponent>)
      : {};
  return {
    status:
      record.status === "ready" ? "ready" : record.status === "starting" ? "starting" : "not_ready",
    components,
  };
}

export function sanitizeDesktopRuntimeError(_error: unknown): string {
  return "无法连接 MDOS 本地服务。请确认本机依赖已启动，然后重试。";
}

export function sanitizeDesktopRuntimeHint(value: unknown): string {
  if (typeof value !== "string" || !value.trim()) return "当前组件尚未就绪。";
  if (/token|secret|password|\/Users\/|\\Users\\|\.env|postgres(?:ql)?:\/\//i.test(value)) {
    return "当前组件尚未就绪，请检查本机服务状态。";
  }
  return value.slice(0, 240);
}

export const DESKTOP_REBOOTSTRAP_EVENT = "mdos:desktop-rebootstrap";

export function requestDesktopRebootstrap(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(DESKTOP_REBOOTSTRAP_EVENT));
}
