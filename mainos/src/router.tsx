import { QueryClient } from "@tanstack/react-query";
import type { RouterHistory } from "@tanstack/history";
import { createRouter } from "@tanstack/react-router";
import { routeTree } from "./routeTree.gen";

interface RouterOptions {
  history?: RouterHistory;
}

export const getRouter = ({ history }: RouterOptions = {}) => {
  const queryClient = new QueryClient();

  const router = createRouter({
    routeTree,
    context: { queryClient },
    history,
    scrollRestoration: true,
    defaultPreloadStaleTime: 0,
  });

  return router;
};
