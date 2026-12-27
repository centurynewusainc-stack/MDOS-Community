import type { ReactNode } from "react";

import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";

export function WorkspacePageShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar />
        <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>
  );
}
