// What a stop touches and what it leaves alone, before it is confirmed (Figma V3.1, dialog "Emergency stop").
import { Fragment } from "react";
import { useT } from "../lib/i18n";

export function StopScope({ items }: { items: Array<[string, string]> }) {
  const t = useT();
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 rounded-lg border border-line p-3 text-[13px]">
      {items.map(([k, v]) => <Fragment key={k}><dt className="text-ink-3">{t(k)}</dt><dd className="font-medium text-ink">{t(v)}</dd></Fragment>)}
    </dl>
  );
}
