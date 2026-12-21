// A chart over the whole window (V3.1 R1). Only its box grows: the data, the zoom and the selection stay. Escape or the same button ends it.
import { useEffect, useState } from "react";
import { useT } from "../lib/i18n";
import { Icon } from "./icons";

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
  return (
    <button type="button" onClick={onClick} aria-pressed={full} aria-label={t(full ? "Leave full screen" : "Full screen")} title={t(full ? "Leave full screen (Esc)" : "Full screen")}
      className="grid size-8 shrink-0 place-items-center rounded-lg border border-field bg-surface-2 text-ink hover:border-ink-3"><Icon name={full ? "leave" : "fs"} /></button>
  );
}
