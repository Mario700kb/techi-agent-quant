// A chart over the whole window (V3.1 R1). Only its box grows: the data, the zoom and the selection stay. Escape or the same button ends it.
import { Maximize2, Minimize2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useT } from "../lib/i18n";

export const FULL_BOX = "fixed inset-0 z-50 overflow-auto bg-surface p-4 lg:p-6";

/** ``height``: what is left of the window for the chart itself while it is full, else null. */
export function useFullScreen(around = 150): { full: boolean; height: number | null; toggle: () => void } {
  const [full, setFull] = useState(false);
  const [height, setHeight] = useState<number | null>(null);
  useEffect(() => {
    if (!full) return setHeight(null);
    const fit = () => setHeight(Math.max(240, window.innerHeight - around));
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setFull(false); };
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden"; // the page behind stays where it is
    fit();
    window.addEventListener("resize", fit);
    window.addEventListener("keydown", onKey);
    return () => { document.body.style.overflow = overflow; window.removeEventListener("resize", fit); window.removeEventListener("keydown", onKey); };
  }, [full, around]);
  return { full, height, toggle: () => setFull((v) => !v) };
}

export function FullScreenButton({ full, onClick }: { full: boolean; onClick: () => void }) {
  const t = useT();
  const Icon = full ? Minimize2 : Maximize2;
  return (
    <button type="button" onClick={onClick} aria-pressed={full} aria-label={t(full ? "Leave full screen" : "Full screen")} title={t(full ? "Leave full screen (Esc)" : "Full screen")}
      className="grid size-8 place-items-center rounded-lg border border-line text-ink-2 hover:bg-surface-2 hover:text-ink"><Icon className="size-3.5" aria-hidden /></button>
  );
}
