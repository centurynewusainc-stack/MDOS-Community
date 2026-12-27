import { createContext, useContext, useState, useEffect, useCallback, type ReactNode } from "react";
import { useRouter } from "@tanstack/react-router";
import {
  authAPI,
  orgAPI,
  type User,
  type Organization,
  type MemberMeResponse,
  getToken,
  setToken,
  clearToken,
  isDesktopAPIConfigured,
} from "@/lib/api/client";
import { requestDesktopRebootstrap } from "@/lib/desktop/runtime";

interface AuthContextType {
  user: User | null;
  org: Organization | null;
  role: string | null;
  permissions: MemberMeResponse["permissions"] | null;
  loading: boolean;
  login: (email: string, password: string, totpCode?: string) => Promise<void>;
  logout: () => void;
  refreshRole: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType>({
  user: null,
  org: null,
  role: null,
  permissions: null,
  loading: true,
  login: async () => {},
  logout: () => {},
  refreshRole: async () => {},
});

const publicPaths = ["/login"];

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [org, setOrg] = useState<Organization | null>(null);
  const [role, setRole] = useState<string | null>(null);
  const [permissions, setPermissions] = useState<MemberMeResponse["permissions"] | null>(null);
  const [loading, setLoading] = useState(true);
  const [isClient, setIsClient] = useState(false);
  const router = useRouter();

  const refreshRole = useCallback(async (orgId?: string) => {
    const targetOrgId =
      orgId || (typeof localStorage !== "undefined" ? localStorage.getItem("mdos_org_id") : null);
    if (!targetOrgId) return;
    try {
      const me = await orgAPI.myRole(targetOrgId);
      setRole(me.role);
      setPermissions(me.permissions);
    } catch {
      setRole(null);
      setPermissions(null);
    }
  }, []);

  useEffect(() => {
    setIsClient(true);
    const token = getToken();
    if (token) {
      Promise.all([authAPI.me(), authAPI.organizations()])
        .then(([u, orgs]) => {
          setUser(u);
          const firstOrg = orgs[0] || null;
          setOrg(firstOrg);
          if (firstOrg) {
            localStorage.setItem("mdos_org_id", firstOrg.id);
            refreshRole(firstOrg.id);
          }
        })
        .catch(() => {
          clearToken();
          if (isDesktopAPIConfigured()) {
            requestDesktopRebootstrap();
          } else if (
            typeof window !== "undefined" &&
            !publicPaths.includes(window.location.pathname)
          ) {
            router.navigate({ to: "/login" });
          }
        })
        .finally(() => setLoading(false));
    } else {
      setLoading(false);
      if (isDesktopAPIConfigured()) {
        requestDesktopRebootstrap();
      } else if (typeof window !== "undefined" && !publicPaths.includes(window.location.pathname)) {
        router.navigate({ to: "/login" });
      }
    }
  }, [refreshRole, router]);

  const login = async (email: string, password: string, totpCode?: string) => {
    const res = await authAPI.login(email, password, totpCode);
    setToken(res.access_token);
    setUser(res.user);
    const orgs = await authAPI.organizations();
    const firstOrg = orgs[0] || null;
    setOrg(firstOrg);
    if (firstOrg) {
      localStorage.setItem("mdos_org_id", firstOrg.id);
      await refreshRole(firstOrg.id);
    }
  };

  const logout = () => {
    const desktop = isDesktopAPIConfigured();
    clearToken();
    localStorage.removeItem("mdos_org_id");
    setUser(null);
    setOrg(null);
    setRole(null);
    setPermissions(null);
    if (desktop) {
      requestDesktopRebootstrap();
    } else {
      router.navigate({ to: "/login" });
    }
  };

  return (
    <AuthContext.Provider
      value={{ user, org, role, permissions, loading, login, logout, refreshRole }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
