// The place of the global AI Assistant in the layout: ONE button on every page (in the header, on a phone the sixth tab) that opens and closes one
// drawer. It is closed at every load and never opens by itself; what waits for the operator is only a number on the button. Closed, the drawer is not
// in the page at all and only its small state is read. Open, it stays while the operator changes pages, and the page keeps its stops and its banners:
//   beside  from 1720 px: a column next to the page, which gets narrower and stays usable;
//   below   full screen, and always between 768 and 1719 px: the page keeps the strip that holds its stops and banners, the drawer takes the rest;
//   whole   on a phone: the whole window, closed by the button in its fixed header.
import { useQueryClient } from "@tanstack/react-query";
import { Component, lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useAssistantState } from "../../api/hooks";
import type { AssistantKind } from "../../api/types";
import { T, useT } from "../../lib/i18n";
import { Icon } from "../icons";
import { Button, cx, EmptyState, Loading } from "../ui";

const AssistantPanel = lazy(() => import("./AssistantPanel").then((m) => ({ default: m.AssistantPanel })));
const PANEL_ID = "assistant-panel";

export interface AssistantPage { path: string; area: string | null; view: string | null }
/** What is kept while the drawer is closed, until the dashboard is loaded again: which conversation, and what was typed. */
export interface AssistantMemory { selected: string | null; draft: string; kind: AssistantKind }

function useAtMost(width: number): boolean {
  const query = () => (typeof window.matchMedia === "function" ? window.matchMedia(`(max-width: ${width}px)`) : null);
  const [matches, setMatches] = useState(() => query()?.matches ?? false);
  useEffect(() => {
    const media = query();
    const onChange = () => setMatches(media?.matches ?? false);
    media?.addEventListener("change", onChange);
    return () => media?.removeEventListener("change", onChange);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return matches;
}

/** The height of the page above the drawer: down to its last stop or banner, a whole engine header when there is room. The drawer keeps at least
 *  440 px or half of the height; then the strip scrolls, and ``scroll`` brings the last stop into it. */
export function pageStrip(stops: number[], heads: number[], available: number): { height: number; scroll: number } {
  const least = Math.max(0, ...stops), most = Math.max(least, ...heads);
  if (most === 0) return { height: 0, scroll: 0 };
  const height = Math.min(most + 16, Math.max(available - 440, Math.round(available / 2)));
  return { height, scroll: Math.max(0, least + 16 - height) };
}

/** Keeps the strip as high as the page's own stops need, while the page loads, changes or wraps. */
function useStrip(active: boolean, path: string) {
  const main = useRef<HTMLElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const [frame, body] = [main.current, content.current];
    if (!active || !frame || !body) return;
    let scrolled = -1;
    const measure = () => {
      const top = frame.getBoundingClientRect().top - frame.scrollTop;
      const bottoms = (what: string) => [...body.querySelectorAll(`[data-keep=${what}]`)].map((el) => el.getBoundingClientRect()).filter((box) => box.height > 0).map((box) => box.bottom - top);
      const strip = pageStrip(bottoms("stop"), bottoms("head"), frame.parentElement?.clientHeight ?? 0);
      setHeight(strip.height);
      if (strip.scroll !== scrolled) { // only when the place of the stops changed: the operator may scroll the strip
        scrolled = strip.scroll;
        frame.style.height = `${strip.height}px`;
        frame.scrollTop = strip.scroll;
      }
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(body);
    if (frame.parentElement) observer.observe(frame.parentElement);
    return () => observer.disconnect();
  }, [active, path]);
  return { main, content, height };
}

/** The panel's code could not be loaded (typically after a new release). */
class PanelBoundary extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex='-1'])";

export function useAssistantDock(page: AssistantPage, shown: boolean) {
  const t = useT();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState(false);
  const [memory, setMemory] = useState<AssistantMemory>({ selected: null, draft: "", kind: "general" });
  const phone = useAtMost(767), tablet = useAtMost(1023), middle = useAtMost(1719);
  const state = useAssistantState(open, shown);
  const button = useRef<HTMLButtonElement>(null);
  const available = shown && state.data?.available === true;
  const place = !open || !available ? "closed" : phone ? "whole" : middle || full ? "below" : "beside";
  const strip = useStrip(place === "below", page.path);

  const close = useCallback(() => {
    setOpen(false);
    setFull(false);
    button.current?.focus();
  }, []);
  const toggle = () => {
    if (open) return close();
    void client.invalidateQueries({ queryKey: ["assistant", "state"] }); // up to a minute old while it was closed
    setOpen(true);
  };
  const whole = place === "whole", below = place === "below";
  useEffect(() => {
    if (!whole) return;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden"; // the page behind stays where it is
    return () => { document.body.style.overflow = overflow; };
  }, [whole]);

  /** What the layout gives to the page's own frame. The page is never inert while a part of it is seen. */
  const frame = {
    column: below && "h-dvh", row: below ? "flex min-h-0 flex-1 flex-col" : "flex flex-1 items-start", content: strip.content,
    main: { ref: strip.main, "data-beside": place === "beside" || undefined, inert: below && strip.height === 0, style: below ? { height: strip.height } : undefined }, size: below ? "relative shrink-0 overflow-y-auto" : "flex-1",
    banners: below ? "sticky -top-4 z-20 bg-canvas lg:-top-6 2xl:-top-7" : undefined, // the strip may scroll to the stops: a banner stays above them
  };
  if (!available) return { launcher: null, tab: null, panel: null, frame };

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.currentTarget.querySelector("[role=dialog]")) return; // an approval is being confirmed, wherever the focus is: its dialog comes first
    if (event.key === "Escape") {
      event.stopPropagation();
      close();
    } else if (event.key === "Tab" && whole) {
      const stops = [...event.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.offsetParent !== null);
      const [first, last] = [stops[0], stops.at(-1)];
      const at = document.activeElement;
      if (event.shiftKey ? at === first || at === event.currentTarget : at === last) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    }
  };
  const waiting = state.data?.waiting_approval ?? 0;
  const name = waiting > 0 ? t("AI Assistant: {n} tasks wait for your approval", { n: waiting }) : t("AI Assistant");
  const one = { ref: button, type: "button" as const, onClick: toggle, "aria-expanded": open, "aria-controls": open ? PANEL_ID : undefined, "aria-label": name, title: name, "data-testid": "assistant-button" };
  const count = waiting > 0 && <span aria-hidden className={cx("num grid h-4 min-w-4 place-items-center rounded-full bg-amber-500 px-1 text-[10px] font-semibold text-canvas", phone && "absolute -right-3.5 -top-2")}>{waiting > 99 ? "99+" : waiting}</span>;
  return {
    frame,
    launcher: !phone && (
      <button {...one} className={cx("inline-flex h-8 shrink-0 items-center gap-2 whitespace-nowrap rounded-full border border-action px-3 text-[13px] font-medium text-ink", open ? "bg-surface-2" : "bg-surface hover:bg-surface-2")}>
        <Icon name="chat" />{t("AI")}{count}
      </button>
    ),
    /** the sixth tab of a phone */
    tab: phone && (
      <button {...one} className="flex min-h-16 min-w-0 flex-col items-center justify-center gap-1 text-[11px] font-medium text-ink-3">
        <span className="relative"><Icon name="chat" size={20} />{count}</span>{t("AI")}
      </button>
    ),
    panel: open && (
      <aside id={PANEL_ID} tabIndex={-1} role={whole ? "dialog" : "complementary"} aria-modal={whole || undefined} aria-label={t("AI Assistant")} data-place={place} onKeyDown={onKeyDown}
        className={cx("flex flex-col bg-surface outline-none",
          whole ? "fixed inset-0 z-50 h-dvh pb-[env(safe-area-inset-bottom)]"
            : below ? cx("relative z-40 mx-4 mb-4 min-h-0 flex-1 rounded-xl border border-line lg:mx-6 2xl:mx-7", strip.height === 0 && "mt-4")
              : "sticky top-20 z-40 my-4 mr-4 h-[calc(100vh-6rem)] w-110 shrink-0 rounded-xl border border-line min-[1920px]:w-160")}>
        <PanelBoundary fallback={(
          <EmptyState title="Could not load the assistant" action={<div className="flex gap-2"><Button onClick={() => window.location.reload()}><T>Reload the dashboard</T></Button><Button onClick={close}><T>Close</T></Button></div>}><T>The dashboard may have been updated. Reload to get the current version.</T></EmptyState>
        )}>
          <Suspense fallback={<Loading />}>
            <AssistantPanel state={state.data!} failed={state.isError} onRetry={() => void state.refetch()} page={page} phone={phone} columns={below && !tablet} full={middle ? null : full} memory={memory}
              onMemory={(patch) => setMemory((now) => ({ ...now, ...(typeof patch === "function" ? patch(now) : patch) }))} onClose={close} onFull={() => setFull((v) => !v)} onLeave={() => { if (middle) close(); else setFull(false); }} />
          </Suspense>
        </PanelBoundary>
      </aside>
    ),
  };
}
