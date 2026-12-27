// The frame of the Controls page (Figma V3.1): a control card with its settings behind one button, and a section that reads nothing until it is opened.
import { ChevronRight } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { useT } from "../lib/i18n";
import { cx } from "./ui";

const TAG = "inline-flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md bg-surface-2 px-3 text-[13px] text-ink-3";

/** ``state`` and ``actions`` stay in sight while the settings are folded: what runs, what waits for the operator, and a stop. */
export function ControlCard({ title, description, settings, state, actions, children }: { title: string; description: string; settings: string; state: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const t = useT();
  const id = useId();
  const [open, setOpen] = useState(false);
  return (
    <section aria-label={t(title)} className="min-w-0 rounded-xl border border-line bg-surface">
      <div className="p-4">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <h2 className="text-lg font-semibold leading-7 text-ink">{t(title)}</h2>
          <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)} className={cx(TAG, "hover:text-ink max-sm:h-11")}>
            {t(settings)}<ChevronRight className={cx("size-3.5", open && "rotate-90")} aria-hidden />
          </button>
        </div>
        <p className="mt-1 text-sm text-ink-3">{t(description)}</p>
        <div className="mt-3 flex min-h-8 flex-wrap items-center gap-2">{state}{actions}</div>
      </div>
      <div id={id} hidden={!open} className="border-t border-line p-4">{open && children}</div>
    </section>
  );
}

/** Built, and read from the server, only while it is open. */
export function SectionFold({ title, description, tag, children }: { title: string; description: string; tag: string; children: ReactNode }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  return (
    <details data-fold="lazy" className="group/section min-w-0 rounded-xl border border-line bg-surface" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="flex min-h-14 cursor-pointer list-none items-center gap-4 px-4 py-2 [&::-webkit-details-marker]:hidden">
        <div className="min-w-0 flex-1">
          <h2 className="text-base font-semibold leading-6 text-ink">{t(title)}</h2>
          <p className="text-[13px] leading-5 text-ink-3">{t(description)}</p>
        </div>
        <span className={cx(TAG, "max-md:hidden 2xl:w-60")}>{t(tag)}</span>
        <ChevronRight className="size-4 shrink-0 text-ink-3 transition-transform group-open/section:rotate-90" aria-hidden />
      </summary>
      <div className="border-t border-line p-4 max-sm:p-3">{open && children}</div>
    </details>
  );
}

/** A choice from a list in a row of filters. */
export function Pick({ label, value, onChange, options, first }: { label: string; value: string; onChange: (value: string) => void; options: ReadonlyArray<readonly [string, string]>; /** the entry for "all" */ first?: string }) {
  const t = useT();
  return (
    <select aria-label={t(label)} value={value} onChange={(e) => onChange(e.target.value)}
      className="h-8 max-w-full rounded-lg border border-line bg-surface-2 px-2 text-[13px] text-ink max-sm:h-11 sm:max-w-64">
      {first !== undefined && <option value="">{t(first)}</option>}
      {options.map(([key, name]) => <option key={key} value={key}>{t(name)}</option>)}
    </select>
  );
}
