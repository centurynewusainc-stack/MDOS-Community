import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth/AuthProvider";
import { authAPI, setToken } from "@/lib/api/client";
import { isDesktopBuild } from "@/lib/desktop/runtime";

export const Route = createFileRoute("/login/")({
  component: LoginPage,
});

function LoginPage() {
  const { login } = useAuth();
  const desktop = isDesktopBuild();
  const inviteToken =
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("invite")
      : null;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [totp, setTotp] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (desktop && typeof window !== "undefined") window.location.hash = "#/";
  }, [desktop]);

  if (desktop) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <p className="text-sm text-muted-foreground">正在打开本地工作区…</p>
      </div>
    );
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      if (inviteToken) {
        const response = await authAPI.acceptInvitation(inviteToken, password, fullName);
        setToken(response.access_token);
      } else {
        await login(email, password, totp || undefined);
      }
      if (typeof window !== "undefined") {
        window.location.href = "/";
      }
    } catch (err: any) {
      setError(err.message || "Login failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-background">
      <div className="w-full max-w-md p-8">
        <div className="mb-8 text-center">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-[image:var(--gradient-executive)]">
            <span className="text-xl font-bold text-gold">M</span>
          </div>
          <h1 className="text-2xl font-semibold text-foreground">MDOS</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {inviteToken ? "接受组织邀请并设置账户" : "企业 AI 决策操作系统"}
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          {error && (
            <div className="rounded-lg border border-danger/20 bg-danger/10 p-3 text-sm text-danger">
              {error}
            </div>
          )}

          {!inviteToken && (
            <div>
              <label className="mb-1.5 block text-sm font-medium text-foreground">Email</label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-sm outline-none focus:border-ring focus:ring-2 focus:ring-ring/20"
                required
              />
            </div>
          )}

          {inviteToken && (
            <div>
              <label className="mb-1.5 block text-sm font-medium text-foreground">姓名</label>
              <input
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-sm outline-none focus:border-ring focus:ring-2 focus:ring-ring/20"
                required
              />
            </div>
          )}

          {!inviteToken && (
            <div>
              <label className="mb-1.5 block text-sm font-medium text-foreground">Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-sm outline-none focus:border-ring focus:ring-2 focus:ring-ring/20"
                required
              />
            </div>
          )}

          <div>
            <label className="mb-1.5 block text-sm font-medium text-foreground">
              认证码（如已开启 2FA）
            </label>
            <input
              type="text"
              inputMode="numeric"
              value={totp}
              onChange={(e) => setTotp(e.target.value)}
              placeholder="6 位动态验证码，未开启可留空"
              className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-sm outline-none focus:border-ring focus:ring-2 focus:ring-ring/20"
            />
          </div>

          <button
            type="submit"
            disabled={
              loading ||
              (inviteToken ? !fullName.trim() || password.length < 10 : !email || !password)
            }
            className="h-10 w-full rounded-lg bg-primary text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
          >
            {loading ? "处理中..." : inviteToken ? "接受邀请" : "登录"}
          </button>
        </form>

        {inviteToken && (
          <p className="mt-4 text-center text-xs text-muted-foreground">
            密码至少 10 位；邀请链接只能使用一次。
          </p>
        )}
      </div>
    </div>
  );
}
