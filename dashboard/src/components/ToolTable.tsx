// The table with tools (V3.1 §8): search, filter chips with counts, column visibility, row density and pages. The rows are the ones the page
// already has: nothing here asks the server, and a filter never hides that rows exist (the counts stay).
import { ChevronLeft, ChevronRight, Columns3, Rows3, Search } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { useDensity, useHiddenColumns } from "../lib/tableView";
import { useT, useTr } from "../lib/i18n";
import { cx, DataTable, EmptyState, type Column } from "./ui";

export interface Chip<T> { id: string; label: string; match: (row: T) => boolean }

const TOOL = "inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-2.5 text-xs text-ink-3 hover:text-ink";
export const chipClass = (active: boolean) => cx("h-8 whitespace-nowrap rounded-full border px-3 text-[13px] max-sm:h-11 max-sm:px-4", active ? "border-field bg-surface-2 text-ink" : "border-line text-ink-3 hover:text-ink");

export function ToolTable<T>({ id, rows, columns, rowKey, search, chips, empty, pageSize = 20, onRowClick, selected, tools, beside, plain = false, expand }: {
  /** Names the stored column choice. */
  id: string;
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  /** The text of a row the search looks in; no search without it. */
  search?: (row: T) => string;
  chips?: Chip<T>[];
  empty?: ReactNode;
  pageSize?: number;
  onRowClick?: (row: T) => void;
  selected?: string | null;
  tools?: ReactNode;
  /** more choices of the same kind that open elsewhere, after the chips */
  beside?: ReactNode;
  /** Only the chips above the rows (a short list). */
  plain?: boolean;
  /** What a row opens to; the first column then holds its button. */
  expand?: (row: T) => ReactNode;
}) {
  const t = useT();
  const [query, setQuery] = useState("");
  const [chip, setChip] = useState(chips?.[0]?.id ?? "");
  const [page, setPage] = useState(0);
  const [hidden] = useHiddenColumns(id);
  const words = query.trim().toLowerCase();
  const active = chips?.find((c) => c.id === chip) ?? chips?.[0];
  const found = useMemo(() => rows.filter((r) => (!active || active.match(r)) && (!words || !search || search(r).toLowerCase().includes(words))), [rows, active, words, search]);
  const pages = Math.max(1, Math.ceil(found.length / pageSize));
  const at = Math.min(page, pages - 1);
  const shown = columns.filter((c) => !hidden.includes(c.key));
  return (
    <div>
      {(search || (chips && chips.length > 1) || tools || !plain) && <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        {search && (
          <label className="flex h-9 w-full items-center gap-2 rounded-lg border border-field bg-canvas px-3 sm:w-56">
            <Search className="size-4 shrink-0 text-ink-3" aria-hidden />
            <input type="search" value={query} onChange={(e) => { setQuery(e.target.value); setPage(0); }} placeholder={t("Search")} aria-label={t("Search")}
              className="w-full min-w-0 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-3" />
          </label>
        )}
        {chips && chips.length > 1 && (
          <div className="flex flex-wrap gap-2 max-sm:w-full max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:[scrollbar-width:none] max-sm:*:shrink-0" role="group" aria-label={t("Filter")}>
            {chips.map((c) => (
              <button key={c.id} type="button" aria-pressed={active?.id === c.id} onClick={() => { setChip(c.id); setPage(0); }} className={chipClass(active?.id === c.id)}>
                {t(c.label)} · <span className="num">{rows.filter(c.match).length}</span>
              </button>
            ))}
            {beside}
          </div>
        )}
        <div className="ml-auto flex items-center gap-2">{tools}{!plain && rows.length >= 6 && <><DensityToggle /><ColumnMenu id={id} columns={columns} /></>}</div>
      </div>}
      <DataTable rows={found.slice(at * pageSize, (at + 1) * pageSize)} columns={shown.length ? shown : columns} rowKey={rowKey} onRowClick={onRowClick} selected={selected} expand={expand}
        empty={rows.length ? <EmptyState compact title="No row matches the search or the filter" /> : empty} />
      {found.length > 0 && (
        <div className="flex min-h-12 items-center justify-between gap-3 border-t border-line px-4 text-[13px] text-ink-3">
          <span>{t("{n} rows", { n: found.length })}</span>
          {(
            <span className="flex items-center gap-1">
              <button type="button" className="grid size-8 place-items-center max-sm:size-11 rounded-lg border border-field bg-surface-2 text-ink disabled:opacity-45" disabled={at === 0} onClick={() => setPage(at - 1)} aria-label={t("Previous page")}><ChevronLeft className="size-4" aria-hidden /></button>
              <span className="num px-2">{at + 1} / {pages}</span>
              <button type="button" className="grid size-8 place-items-center max-sm:size-11 rounded-lg border border-field bg-surface-2 text-ink disabled:opacity-45" disabled={at >= pages - 1} onClick={() => setPage(at + 1)} aria-label={t("Next page")}><ChevronRight className="size-4" aria-hidden /></button>
            </span>
          )}
        </div>
      )}
    </div>
  );
}

/** One choice for every table. */
export function DensityToggle() {
  const t = useT();
  const [density, setDensity] = useDensity();
  const compact = density === "compact";
  return (
    <button type="button" className={TOOL} aria-pressed={compact} onClick={() => setDensity(compact ? "comfortable" : "compact")} title={t("Row height of every table")}>
      <Rows3 className="size-4" aria-hidden /><span className="hidden sm:inline">{t(compact ? "Compact" : "Comfortable")}</span><span className="sr-only sm:hidden">{t("Compact")}</span>
    </button>
  );
}

function ColumnMenu<T>({ id, columns }: { id: string; columns: Column<T>[] }) {
  const t = useT();
  const tr = useTr();
  const menu = useId();
  const [open, setOpen] = useState(false);
  const [hidden, setHidden] = useHiddenColumns(id);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: Event) => {
      if (event instanceof KeyboardEvent ? event.key === "Escape" : !box.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", close);
    document.addEventListener("pointerdown", close);
    return () => { document.removeEventListener("keydown", close); document.removeEventListener("pointerdown", close); };
  }, [open]);
  const choices = columns.filter((c) => c.header);
  const visible = choices.filter((c) => !hidden.includes(c.key)).length;
  return (
    <div ref={box} className="relative">
      <button type="button" className={TOOL} aria-expanded={open} aria-controls={menu} onClick={() => setOpen(!open)}>
        <Columns3 className="size-4" aria-hidden /><span className="hidden sm:inline">{t("Columns")}</span><span className="sr-only sm:hidden">{t("Columns")}</span>
      </button>
      {open && (
        <fieldset id={menu} className="absolute right-0 top-10 z-20 max-h-80 w-56 overflow-y-auto rounded-lg border border-line bg-surface-2 p-2">
          <legend className="sr-only">{t("Columns")}</legend>
          {choices.map((c) => {
            const on = !hidden.includes(c.key);
            return (
              <label key={c.key} className="flex min-h-9 cursor-pointer items-center gap-2 rounded-md px-2 text-[13px] text-ink hover:bg-surface">
                <input type="checkbox" checked={on} disabled={on && visible === 1} onChange={() => setHidden(on ? [...hidden, c.key] : hidden.filter((k) => k !== c.key))} />{tr(c.header)}
              </label>
            );
          })}
        </fieldset>
      )}
    </div>
  );
}
