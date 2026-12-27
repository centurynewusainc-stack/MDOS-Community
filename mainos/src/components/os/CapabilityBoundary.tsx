import { useRouterState } from "@tanstack/react-router";
import type { ReactNode } from "react";

import { useAuth } from "@/lib/auth/AuthProvider";
import { capabilityForPathname } from "@/lib/product-capabilities";
import { useProductCapabilities } from "@/lib/product-capabilities-provider";
import type { ProductCapabilities } from "@/lib/product-capabilities";
import type { ProductCapabilityState } from "@/lib/product-capabilities-provider";

type CapabilityAuthenticationState = "loading" | "authenticated" | "unauthenticated";

export function resolveCapabilityAuthenticationState(
  authLoading: boolean,
  user: unknown,
): CapabilityAuthenticationState {
  if (authLoading) return "loading";
  return user ? "authenticated" : "unauthenticated";
}

function CapabilityStatusPage({ title, detail }: { title: string; detail: string }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-background px-4">
      <section className="max-w-md rounded-xl border border-border bg-card p-8 text-center shadow-sm">
        <p className="text-sm font-medium text-gold">产品能力门禁</p>
        <h1 className="mt-2 text-2xl font-semibold text-foreground">{title}</h1>
        <p className="mt-3 text-sm leading-6 text-muted-foreground">{detail}</p>
      </section>
    </main>
  );
}

interface CapabilityBoundaryContentProps {
  children: ReactNode;
  pathname: string;
  authenticationState: CapabilityAuthenticationState;
  status: ProductCapabilityState;
  capabilities: ProductCapabilities;
}

export function CapabilityBoundaryContent({
  children,
  pathname,
  authenticationState,
  status,
  capabilities,
}: CapabilityBoundaryContentProps) {
  const capability = capabilityForPathname(pathname);

  if (!capability || authenticationState === "unauthenticated") return <>{children}</>;

  if (authenticationState === "loading") {
    return (
      <CapabilityStatusPage title="正在确认登录状态" detail="正在恢复登录信息，页面暂不会加载。" />
    );
  }

  if (status === "loading") {
    return (
      <CapabilityStatusPage title="正在确认能力状态" detail="正在从服务器确认此功能是否可用。" />
    );
  }

  if (status === "unavailable") {
    return (
      <CapabilityStatusPage
        title="能力状态不可用"
        detail="当前无法确认产品能力状态。为保护数据和操作，页面未被加载。"
      />
    );
  }

  const currentCapability = capabilities[capability];
  if (!currentCapability) {
    return (
      <CapabilityStatusPage
        title="能力状态不可用"
        detail="服务器未返回此功能的能力状态。为保护数据和操作，页面未被加载。"
      />
    );
  }

  if (!currentCapability.enabled) {
    return <CapabilityStatusPage title="尚未验收" detail={currentCapability.reason} />;
  }

  return <>{children}</>;
}

export function CapabilityBoundary({ children }: { children: ReactNode }) {
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const { user, loading: authLoading } = useAuth();
  const { status, capabilities } = useProductCapabilities();
  const authenticationState = resolveCapabilityAuthenticationState(authLoading, user);

  return (
    <CapabilityBoundaryContent
      pathname={pathname}
      authenticationState={authenticationState}
      status={status}
      capabilities={capabilities}
    >
      {children}
    </CapabilityBoundaryContent>
  );
}
