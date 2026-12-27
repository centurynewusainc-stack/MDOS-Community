export interface ProductCapability {
  stage: string;
  status: "stable" | "unaccepted";
  enabled: boolean;
  reason: string;
}

export type ProductCapabilities = Record<string, ProductCapability>;

export interface ProductNavigationItem {
  capability: string;
  to: string;
  [key: string]: unknown;
}

const capabilityRoutes: ReadonlyArray<readonly [string, string]> = [
  ["/memories", "memories"],
  ["/daily", "daily_actions"],
  ["/decisions", "decisions"],
  ["/email", "email"],
  ["/calendar", "calendar"],
  ["/continuity", "continuity"],
  ["/meetings", "meetings"],
  ["/executions", "executions"],
  ["/growth", "growth"],
  ["/executive", "executive"],
  ["/timeline", "timeline"],
  ["/knowledge", "documents"],
  ["/agents", "agents"],
  ["/projects", "projects"],
  ["/workflows", "workflows"],
  ["/analytics", "analytics"],
  ["/team", "organizations"],
  ["/settings", "organization_settings"],
  ["/search", "search"],
  ["/notifications", "notifications"],
  ["/", "dashboard"],
];

export function capabilityForPathname(pathname: string): string | undefined {
  for (const [route, capability] of capabilityRoutes) {
    if (
      route === "/" ? pathname === route : pathname === route || pathname.startsWith(`${route}/`)
    ) {
      return capability;
    }
  }
}

export function visibleNavigationItems<T extends ProductNavigationItem>(
  items: readonly T[],
  capabilities: ProductCapabilities,
): T[] {
  return items.filter((item) => capabilities[item.capability]?.enabled === true);
}
