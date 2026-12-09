import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import { App } from "./App";
import { preloadRememberedLanguage } from "./lib/i18nDictionary";
import { createQueryClient } from "./lib/queryClient";
import "./index.css";

// Query defaults and the polling policy: lib/queryClient.ts, lib/queryPolicy.ts.
const queryClient = createQueryClient();
// P2-04: an Albanian device starts the dictionary chunk now, in parallel with the sign-in check and the settings read.
preloadRememberedLanguage();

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
