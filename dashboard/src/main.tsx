import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApiError } from "./api/client";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import { App } from "./App";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // AQ #16: a 503 "database busy" is retried a little later (the server said so); other errors once
      retry: (failures, error) => failures < (error instanceof ApiError && error.status === 503 ? 3 : 1),
      retryDelay: (attempt, error) => (error instanceof ApiError && error.status === 503 ? 2_000 * (attempt + 1) : 1_000),
      refetchOnWindowFocus: true,
      staleTime: 5_000,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);

// Installable app (PWA): the worker only shows an offline page when the server is unreachable;
// it never caches API data. Production only, so the Vite dev server is unaffected.
if (import.meta.env.PROD && "serviceWorker" in navigator && window.isSecureContext) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => undefined);
  });
}
