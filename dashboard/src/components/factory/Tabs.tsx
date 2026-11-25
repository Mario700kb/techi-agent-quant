// v03.4.5: an accessible tab control whose selection lives in the URL (?tab=backtests), so a tab can be
// linked and survives a reload. WAI-ARIA tabs pattern: role tablist / tab / tabpanel, roving tabindex,
// ArrowLeft / ArrowRight / Home / End move the focus and select (automatic activation).
import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import { useT } from "../../lib/i18n";
import { cx } from "../ui";

export interface TabDef<K extends string> {
  id: K;
  label: string;
}

/** One URL search parameter as state; other parameters are kept. ``null`` removes it. */
export function useSearchParam(key: string): [string | null, (value: string | null, extra?: Record<string, string | null>) => void] {
  const [search, setSearch] = useSearchParams();
  const set = (value: string | null, extra: Record<string, string | null> = {}) => {
    const next = new URLSearchParams(search);
    for (const [k, v] of Object.entries({ [key]: value, ...extra })) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    setSearch(next);
  };
  return [search.get(key), set];
}

/** The selected tab from ``?{param}=``; an unknown or missing value selects the first tab. */
export function useTab<K extends string>(tabs: ReadonlyArray<TabDef<K>>, param = "tab"): [K, (id: K, extra?: Record<string, string | null>) => void] {
  const [raw, set] = useSearchParam(param);
  const current = tabs.find((t) => t.id === raw)?.id ?? tabs[0]!.id;
  return [current, (id, extra) => set(id, extra)];
}

export function TabBar<K extends string>({ tabs, selected, onSelect, label, idPrefix }: {
  tabs: ReadonlyArray<TabDef<K>>;
  selected: K;
  onSelect: (id: K) => void;
  label: string;
  idPrefix: string;
}) {
  const t = useT();
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const last = tabs.length - 1;
    const target = event.key === "ArrowRight" ? (index === last ? 0 : index + 1)
      : event.key === "ArrowLeft" ? (index === 0 ? last : index - 1)
      : event.key === "Home" ? 0 : event.key === "End" ? last : null;
    if (target === null) return;
    event.preventDefault();
    const id = tabs[target]!.id;
    onSelect(id);
    refs.current[id]?.focus();
  };
  return (
    <div role="tablist" aria-label={t(label)} aria-orientation="horizontal"
      className="-mx-1 mb-4 flex gap-0.5 overflow-x-auto border-b border-line px-1 [scrollbar-width:thin]">
      {tabs.map((tab, index) => {
        const active = tab.id === selected;
        return (
          <button
            key={tab.id}
            ref={(el) => { refs.current[tab.id] = el; }}
            type="button"
            role="tab"
            id={`${idPrefix}-tab-${tab.id}`}
            aria-controls={`${idPrefix}-panel-${tab.id}`}
            aria-selected={active}
            tabIndex={active ? 0 : -1}
            onClick={() => onSelect(tab.id)}
            onKeyDown={(event) => move(event, index)}
            className={cx(
              "-mb-px shrink-0 whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 rounded-t-md",
              active ? "border-accent text-ink" : "border-transparent text-ink-3 hover:border-line hover:text-ink-2",
            )}
          >
            {t(tab.label)}
          </button>
        );
      })}
    </div>
  );
}

/** Every panel exists (so each tab's aria-controls resolves); only the selected one is rendered. */
export function TabPanels<K extends string>({ tabs, selected, idPrefix, render }: {
  tabs: ReadonlyArray<TabDef<K>>;
  selected: K;
  idPrefix: string;
  render: (id: K) => ReactNode;
}) {
  return (
    <>
      {tabs.map((tab) => (
        <div key={tab.id} role="tabpanel" id={`${idPrefix}-panel-${tab.id}`} aria-labelledby={`${idPrefix}-tab-${tab.id}`}
          hidden={tab.id !== selected} tabIndex={tab.id === selected ? 0 : -1} className="focus-visible:outline-none">
          {tab.id === selected && render(tab.id)}
        </div>
      ))}
    </>
  );
}
