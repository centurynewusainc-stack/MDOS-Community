import { useEffect } from "react";
import { toast } from "sonner";

import { applyContinuityOAuthCallbackFeedback } from "@/lib/continuity";

type CallbackBrowserWindow = Pick<Window, "location" | "history">;

function defaultNotify(kind: "success" | "error", message: string) {
  if (kind === "success") toast.success(message);
  else toast.error(message);
}

export function ContinuityOAuthCallbackFeedback({
  browserWindow,
  notify = defaultNotify,
}: {
  browserWindow?: CallbackBrowserWindow;
  notify?: (kind: "success" | "error", message: string) => void;
}) {
  useEffect(() => {
    const currentWindow = browserWindow ?? window;
    applyContinuityOAuthCallbackFeedback({
      search: currentWindow.location.search,
      pathname: currentWindow.location.pathname,
      hash: currentWindow.location.hash,
      historyState: currentWindow.history.state,
      replaceState: (state, title, url) => currentWindow.history.replaceState(state, title, url),
      notify,
    });
  }, [browserWindow, notify]);

  return null;
}
