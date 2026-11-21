// Install the dashboard as an app (PWA). Chrome / Edge / Android fire `beforeinstallprompt`;
// Safari on iPhone installs through Share -> "Add to Home Screen" (explained in Settings).
import { Download } from "lucide-react";
import { useEffect, useState } from "react";
import { useT } from "../lib/i18n";
import { cx } from "./ui";

interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

let deferred: InstallPromptEvent | null = null;
const listeners = new Set<() => void>();
if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferred = event as InstallPromptEvent;
    listeners.forEach((l) => l());
  });
  window.addEventListener("appinstalled", () => {
    deferred = null;
    listeners.forEach((l) => l());
  });
}

export function isStandalone(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia?.("(display-mode: standalone)").matches || (navigator as Navigator & { standalone?: boolean }).standalone === true;
}

export function useInstallPrompt(): { available: boolean; install: () => Promise<void> } {
  const [, setTick] = useState(0);
  useEffect(() => {
    const listener = () => setTick((n) => n + 1);
    listeners.add(listener);
    return () => void listeners.delete(listener);
  }, []);
  return {
    available: deferred !== null && !isStandalone(),
    install: async () => {
      const event = deferred;
      if (!event) return;
      await event.prompt();
      await event.userChoice.catch(() => undefined);
      deferred = null;
      listeners.forEach((l) => l());
    },
  };
}

export function InstallAppButton({ className }: { className?: string }) {
  const t = useT();
  const { available, install } = useInstallPrompt();
  if (!available) return null;
  return (
    <button type="button" onClick={() => void install()}
      className={cx("flex w-full items-center gap-2 rounded-md bg-[#c4523a]/15 px-2 py-1.5 text-xs font-medium text-[#f08a6c] ring-1 ring-[#c4523a]/30 hover:bg-[#c4523a]/25", className)}>
      <Download className="size-4" aria-hidden />
      {t("Install app")}
    </button>
  );
}
