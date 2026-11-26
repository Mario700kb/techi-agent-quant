// Settings → AI Profiles (v03.5.0): versioned Scalping / Intraday / Swing / Custom bundles for
// live analysis (agent slots, models, prompts, Fusion overrides, scheduler references, context
// expiration) and the versioned prompt texts.
//
// Saving a profile writes a new version that is NOT live. Activating is a separate, explicit,
// confirmed and reauth'd change (a new version of the live selection; Configuration history can
// roll it back). Locks, risk limits, qualification policy, paid gates and daily call limits are not
// part of a profile and cannot be changed here.

import { useState, type FormEvent } from "react";
import { aiRegistry } from "../api/client";
import { useAiProfiles } from "../api/hooks";
import type { AiFusionOverrides, AiProfileContent, AiProfilesView, AiSlot, AiSlotSettings } from "../api/types";
import { Drawer, SettingsTabs, TechDetails } from "../components/kit";
import { FIELD, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, PageHeader, QueryView, Timestamp, type Column } from "../components/ui";
import { DASH } from "../lib/format";
import { T, useT } from "../lib/i18n";

const AGENT: Record<string, string> = { gpt: "GPT", claude: "Claude", gemini: "Gemini", deepseek: "DeepSeek" };
const STYLES = ["scalping", "intraday", "swing", "custom"] as const;
const STYLE_LABEL: Record<string, string> = { imported: "Imported", scalping: "Scalping", intraday: "Intraday", swing: "Swing", custom: "Custom" };
const INVALIDATE = [["ai-profiles"], ["config-versions"], ["analysis-config"]];
type Profile = AiProfilesView["profiles"][number];

export function AiProfilesPage() {
  const profiles = useAiProfiles();
  const until = profiles.data?.reauth_expires_at ?? null;
  const reauth = useReauth(useWindowOpen(until), INVALIDATE);
  return (
    <>
      <PageHeader title="AI Profiles" description="Versioned bundles for live analysis: agents, models, prompts and Fusion settings. Saving never changes the live analysis; activating does." />
      <SettingsTabs />
      <QueryView query={profiles}>{(data) => <ProfilesBody data={data} ask={reauth.ask} />}</QueryView>
      {reauth.dialog}
    </>
  );
}

function ProfilesBody({ data, ask }: { data: AiProfilesView; ask: Ask }) {
  const t = useT();
  const [editing, setEditing] = useState<{ key: string; base: number | null; content: AiProfileContent } | null>(null);
  const [creating, setCreating] = useState(false);
  const live = data.live;
  const activate = (p: Profile) => ask({
    title: "Activate AI profile",
    detail: t("{name} v{version} becomes the live profile: the next analysis runs use its agents, models, prompts and Fusion settings. The previous selection stays in Configuration history and can be rolled back.", { name: p.latest.content.name, version: p.latest_version }),
    confirmLabel: "Activate",
    danger: true,
    run: (r) => aiRegistry.activateProfile(p.key, p.latest_version, r),
  });
  const columns: Column<Profile>[] = [
    { key: "name", header: "Profile", cell: (p) => (
      <div><div className="text-ink">{p.latest.content.name}</div><div className="font-mono text-[11px] text-ink-3">{p.key}</div></div>
    ) },
    { key: "style", header: "Style", cell: (p) => t(STYLE_LABEL[p.latest.content.style] ?? p.latest.content.style) },
    { key: "version", header: "Latest version", align: "right", cell: (p) => <span className="num">v{p.latest_version}</span> },
    { key: "live", header: "Live", cell: (p) => p.live_version !== null
      ? <Badge tone={p.live_version === p.latest_version ? "ok" : "warn"}>{p.live_version === p.latest_version ? t("LIVE v{v}", { v: p.live_version }) : t("LIVE v{v} · newer v{n} not live", { v: p.live_version, n: p.latest_version })}</Badge>
      : <span className="text-xs text-ink-3">{t("not live")}</span> },
    { key: "updated", header: "Saved", hideBelow: "md", cell: (p) => <Timestamp iso={p.updated_at} /> },
    { key: "actions", header: "", align: "right", cell: (p) => (
      <div className="flex justify-end gap-1.5">
        <Button onClick={() => setEditing({ key: p.key, base: p.latest_version, content: p.latest.content })}><T>Edit</T></Button>
        <Button tone="primary" disabled={p.live_version === p.latest_version} onClick={() => activate(p)}>{t("Activate v{v}", { v: p.latest_version })}</Button>
      </div>
    ) },
  ];
  const imported = data.profiles.find((p) => p.key === "current-imported")?.latest.content;
  return (
    <div className="space-y-4">
      <section aria-label={t("Live AI profile")} className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-sm">
        <span className="text-ink-3">{t("Live profile")}</span>
        <span className="font-medium text-ink">{live.name}</span>
        <span className="num text-ink-3">{live.version !== null ? `v${live.version}` : DASH}</span>
        {live.is_default
          ? <Badge tone="neutral" title={t("Account models, the shipped prompt and fusion_config.yaml as they are")}>{t("DEFAULT BEHAVIOUR")}</Badge>
          : <Badge tone="warn">{t("CUSTOMISED")}</Badge>}
        <span className="text-xs text-ink-3">{t("Agents on: {list}", { list: Object.entries(live.slots).filter(([, s]) => s.enabled).map(([a]) => AGENT[a] ?? a).join(", ") || DASH })}</span>
        <span className="ml-auto text-xs text-ink-3">{t("Not part of a profile: {list}", { list: data.not_editable.join(", ") })}</span>
      </section>
      <Card title="Profiles" padded={false} actions={<Button tone="primary" disabled={!imported} onClick={() => setCreating(true)}><T>New profile</T></Button>}>
        <DataTable rows={data.profiles} columns={columns} rowKey={(p) => p.key} dense sticky />
      </Card>
      <Prompts data={data} ask={ask} />
      {creating && imported && (
        <NewProfile onClose={() => setCreating(false)} taken={data.profiles.map((p) => p.key)}
          onStart={(key, style) => { setCreating(false); setEditing({ key, base: null, content: { ...imported, style, name: t(STYLE_LABEL[style] ?? style), description: "" } }); }} />
      )}
      {editing && <ProfileEditor data={data} ask={ask} profileKey={editing.key} base={editing.base} initial={editing.content} onClose={() => setEditing(null)} />}
    </div>
  );
}

function NewProfile({ onClose, onStart, taken }: { onClose: () => void; onStart: (key: string, style: AiProfileContent["style"]) => void; taken: string[] }) {
  const t = useT();
  const [style, setStyle] = useState<(typeof STYLES)[number]>("intraday");
  const [key, setKey] = useState("intraday");
  const valid = /^[a-z0-9][a-z0-9._-]{0,63}$/.test(key) && !taken.includes(key);
  return (
    <Drawer title={t("New profile")} label="New profile" onClose={onClose}>
      <form className="space-y-3" aria-label={t("New profile")} onSubmit={(e) => { e.preventDefault(); if (valid) onStart(key, style); }}>
        <label className="block text-xs text-ink-3">{t("Style")}
          <select className={FIELD} value={style} onChange={(e) => { const s = e.target.value as (typeof STYLES)[number]; setStyle(s); setKey(s); }}>
            {STYLES.map((s) => <option key={s} value={s}>{t(STYLE_LABEL[s] ?? s)}</option>)}
          </select>
        </label>
        <label className="block text-xs text-ink-3">{t("Profile key (a-z 0-9 . _ -)")}
          <input className={`${FIELD} font-mono`} value={key} onChange={(e) => setKey(e.target.value.toLowerCase())} />
        </label>
        {!valid && <p className="text-xs text-amber-500">{t("Use a new key of a-z 0-9 . _ - (up to 64 characters).")}</p>}
        <p className="text-xs text-ink-3">{t("The new profile starts as a copy of the imported one and is not live until you activate it.")}</p>
        <Button type="submit" tone="primary" disabled={!valid}><T>Continue</T></Button>
      </form>
    </Drawer>
  );
}

const num = (text: string): number | null => (text.trim() === "" || !Number.isFinite(Number(text)) ? null : Number(text));

function fileFusion(data: AiProfilesView): AiFusionOverrides {
  const f = data.fusion_file;
  return {
    weights: f ? Object.fromEntries(data.slots.map((s) => [s, f.weights[s] ?? 0])) : Object.fromEntries(data.slots.map((s) => [s, 0.25])),
    min_agreeing_agents: f?.min_agreeing_agents ?? data.floors.min_agreeing_agents,
    thresholds: f ? { strong_buy: f.thresholds.strong_buy, buy: f.thresholds.buy, sell: f.thresholds.sell, strong_sell: f.thresholds.strong_sell } : { strong_buy: 0.5, buy: 0.35, sell: -0.35, strong_sell: -0.5 },
    regime_min_agreement_ratio: f?.regime_min_agreement_ratio ?? data.floors.regime_min_agreement_ratio,
  };
}

function ProfileEditor({ data, ask, profileKey, base, initial, onClose }: {
  data: AiProfilesView; ask: Ask; profileKey: string; base: number | null; initial: AiProfileContent; onClose: () => void;
}) {
  const t = useT();
  const [draft, setDraft] = useState<AiProfileContent>(initial);
  const [note, setNote] = useState("");
  const set = (patch: Partial<AiProfileContent>) => setDraft({ ...draft, ...patch });
  const setSlot = (slot: AiSlot, patch: Partial<AiSlotSettings>) => set({ slots: { ...draft.slots, [slot]: { ...draft.slots[slot], ...patch } } });
  const fusion = draft.fusion;
  const setFusion = (patch: Partial<AiFusionOverrides>) => set({ fusion: { ...(fusion ?? fileFusion(data)), ...patch } });
  const prompts = data.prompts.flatMap((p) => p.versions_list.map((v) => ({ key: p.key, version: v.version, origin: v.origin })));
  const promptValue = (s: AiSlotSettings) => (s.prompt === "builtin" ? "builtin" : `${s.prompt.key}@${s.prompt.version}`);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    ask({
      title: "Save profile version",
      detail: t("A new version of {key} is saved. It does not change the live analysis until it is activated.", { key: profileKey }),
      confirmLabel: "Save version",
      run: (r) => aiRegistry.saveProfile(profileKey, base, r, draft, note || undefined),
      done: onClose,
    });
  };
  return (
    <Drawer title={t("Edit profile")} subtitle={`${profileKey} · ${base !== null ? t("from v{v}", { v: base }) : t("new")}`} label="Profile editor" onClose={onClose}>
      <form onSubmit={submit} aria-label={t("Profile editor")} className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs text-ink-3">{t("Name")}
            <input className={FIELD} required maxLength={64} value={draft.name} onChange={(e) => set({ name: e.target.value })} />
          </label>
          <label className="text-xs text-ink-3">{t("Style")}
            <select className={FIELD} value={draft.style} disabled={draft.style === "imported"} onChange={(e) => set({ style: e.target.value as AiProfileContent["style"] })}>
              {(draft.style === "imported" ? ["imported"] : STYLES).map((s) => <option key={s} value={s}>{t(STYLE_LABEL[s] ?? s)}</option>)}
            </select>
          </label>
          <label className="text-xs text-ink-3 sm:col-span-2">{t("Description")}
            <input className={FIELD} maxLength={500} value={draft.description} onChange={(e) => set({ description: e.target.value })} />
          </label>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm" aria-label={t("Agent slots")}>
            <thead><tr className="border-b border-line text-left text-xs text-ink-3">
              <th className="px-2 py-1.5 font-medium">{t("Agent")}</th><th className="px-2 py-1.5 font-medium">{t("On")}</th>
              <th className="px-2 py-1.5 font-medium">{t("Model")}</th><th className="px-2 py-1.5 font-medium">{t("Prompt")}</th>
            </tr></thead>
            <tbody className="divide-y divide-line">
              {data.slots.map((slot) => {
                const s = draft.slots[slot];
                const options = data.models.filter((m) => m.provider === slot && m.roles.includes(`analysis:${slot}`));
                return (
                  <tr key={slot}>
                    <td className="px-2 py-1.5 text-ink">{AGENT[slot] ?? slot}<div className="text-[11px] text-ink-3">{t("research analyst")}</div></td>
                    <td className="px-2 py-1.5"><input type="checkbox" aria-label={t("{agent} on", { agent: AGENT[slot] ?? slot })} checked={s.enabled} onChange={(e) => setSlot(slot, { enabled: e.target.checked })} /></td>
                    <td className="px-2 py-1.5">
                      <select className={FIELD} aria-label={t("{agent} model", { agent: AGENT[slot] ?? slot })} value={s.model} onChange={(e) => setSlot(slot, { model: e.target.value })}>
                        <option value="account_default">{t("AI account model ({model})", { model: data.account_models[slot] ?? t("no enabled account") })}</option>
                        {options.map((m) => <option key={m.key} value={m.key} disabled={!m.enabled}>{m.display_name} · {m.model_id}{m.enabled ? "" : ` (${t("disabled")})`}</option>)}
                      </select>
                    </td>
                    <td className="px-2 py-1.5">
                      <select className={FIELD} aria-label={t("{agent} prompt", { agent: AGENT[slot] ?? slot })} value={promptValue(s)}
                        onChange={(e) => {
                          const value = e.target.value;
                          if (value === "builtin") return setSlot(slot, { prompt: "builtin" });
                          const [key, version] = value.split("@");
                          setSlot(slot, { prompt: { key: key ?? "", version: Number(version) } });
                        }}>
                        <option value="builtin">{t("Shipped prompt (builtin)")}</option>
                        {prompts.map((p) => <option key={`${p.key}@${p.version}`} value={`${p.key}@${p.version}`}>{p.key} v{p.version}</option>)}
                      </select>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <TechDetails summary={t("Fusion overrides")} defaultOpen={fusion !== null}>
          <label className="flex items-center gap-2 text-sm text-ink">
            <input type="checkbox" checked={fusion === null} onChange={(e) => set({ fusion: e.target.checked ? null : fileFusion(data) })} />
            {t("Use fusion_config.yaml as it is")}
          </label>
          {fusion === null ? (
            data.fusion_file && (
              <p className="mt-2 text-xs text-ink-3 num">
                {t("File: weights {w}; {n} agreeing agents; thresholds buy {buy} / sell {sell}; regime ratio {r}", {
                  w: data.slots.map((s) => `${AGENT[s]} ${data.fusion_file?.weights[s] ?? 0}`).join(", "),
                  n: data.fusion_file.min_agreeing_agents, buy: data.fusion_file.thresholds.buy, sell: data.fusion_file.thresholds.sell, r: data.fusion_file.regime_min_agreement_ratio,
                })}
              </p>
            )
          ) : (
            <div className="mt-3 space-y-3">
              <div className="grid gap-3 sm:grid-cols-4">
                {data.slots.map((slot) => (
                  <label key={slot} className="text-xs text-ink-3">{t("{agent} weight", { agent: AGENT[slot] ?? slot })}
                    <input inputMode="decimal" className={`${FIELD} num text-right`} value={String(fusion.weights?.[slot] ?? 0)}
                      onChange={(e) => setFusion({ weights: { ...(fusion.weights ?? {}), [slot]: num(e.target.value) ?? 0 } })} />
                  </label>
                ))}
              </div>
              <div className="grid gap-3 sm:grid-cols-4">
                {(["strong_buy", "buy", "sell", "strong_sell"] as const).map((k) => (
                  <label key={k} className="text-xs text-ink-3">{t(THRESHOLD_LABEL[k])}
                    <input inputMode="decimal" className={`${FIELD} num text-right`} value={String(fusion.thresholds?.[k] ?? "")}
                      onChange={(e) => setFusion({ thresholds: { ...(fusion.thresholds ?? fileFusion(data).thresholds!), [k]: num(e.target.value) ?? 0 } })} />
                  </label>
                ))}
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="text-xs text-ink-3">{t("Min agreeing agents (at least {n})", { n: data.floors.min_agreeing_agents })}
                  <input type="number" min={data.floors.min_agreeing_agents} max={4} className={`${FIELD} num text-right`} value={fusion.min_agreeing_agents ?? ""}
                    onChange={(e) => setFusion({ min_agreeing_agents: num(e.target.value) })} />
                </label>
                <label className="text-xs text-ink-3">{t("Regime agreement ratio (at least {r})", { r: data.floors.regime_min_agreement_ratio })}
                  <input inputMode="decimal" className={`${FIELD} num text-right`} value={fusion.regime_min_agreement_ratio ?? ""}
                    onChange={(e) => setFusion({ regime_min_agreement_ratio: num(e.target.value) })} />
                </label>
              </div>
              <p className="text-xs text-ink-3">{t("Bounded on the server: never fewer than {n} agreeing agents or a regime ratio below {r}.", { n: data.floors.min_agreeing_agents, r: data.floors.regime_min_agreement_ratio })}</p>
            </div>
          )}
        </TechDetails>

        <TechDetails summary={t("Scheduler references and context")}>
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="text-xs text-ink-3">{t("Schedule profile")}
              <select className={FIELD} value={draft.scheduler.schedule_profile ?? ""} onChange={(e) => set({ scheduler: { ...draft.scheduler, schedule_profile: (e.target.value || null) as AiProfileContent["scheduler"]["schedule_profile"] } })}>
                <option value="">{t("none")}</option><option value="mt5">{"MT5"}</option><option value="binance_spot">{"Binance Spot"}</option>
              </select>
            </label>
            <label className="text-xs text-ink-3">{t("Scheduler mode")}
              <input className={`${FIELD} font-mono`} maxLength={32} value={draft.scheduler.mode ?? ""} placeholder={t("none")}
                onChange={(e) => set({ scheduler: { ...draft.scheduler, mode: e.target.value || null } })} />
            </label>
            <label className="text-xs text-ink-3">{t("Context expiration (minutes)")}
              <input type="number" min={1} max={1440} className={`${FIELD} num text-right`} value={draft.context.expiration_minutes ?? ""} placeholder={t("default")}
                onChange={(e) => set({ context: { expiration_minutes: num(e.target.value) } })} />
            </label>
          </div>
          <p className="mt-2 text-xs text-ink-3">{t("References read by the scheduler; they do not start any analysis by themselves.")}</p>
        </TechDetails>

        <label className="block text-xs text-ink-3">{t("Change note (history)")}
          <input className={FIELD} maxLength={255} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" tone="primary" disabled={!draft.name.trim()}><T>Save as new version</T></Button>
          <Button onClick={onClose}><T>Cancel</T></Button>
          <span className="text-xs text-ink-3">{t("Saved versions are not live until activated.")}</span>
        </div>
      </form>
    </Drawer>
  );
}

const THRESHOLD_LABEL = { strong_buy: "Strong buy score", buy: "Buy score", sell: "Sell score", strong_sell: "Strong sell score" } as const;

// ---------------------------------------------------------------- prompts
function Prompts({ data, ask }: { data: AiProfilesView; ask: Ask }) {
  const t = useT();
  const [open, setOpen] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ key: string; base: number; text: string } | null>(null);
  type Row = AiProfilesView["prompts"][number]["versions_list"][number];
  const rows: Row[] = data.prompts.flatMap((p) => [...p.versions_list].reverse());
  const columns: Column<Row>[] = [
    { key: "key", header: "Prompt", cell: (v) => <span className="font-mono text-xs">{v.key}</span> },
    { key: "version", header: "Version", align: "right", cell: (v) => <span className="num">v{v.version}</span> },
    { key: "origin", header: "Origin", wrap: true, cell: (v) => <span className="text-xs">{v.origin ?? DASH}</span> },
    { key: "chars", header: "Characters", align: "right", cell: (v) => <span className="num">{v.chars.toLocaleString("en-US")}</span> },
    { key: "sha", header: "SHA-256", hideBelow: "md", cell: (v) => <span className="font-mono text-[11px] text-ink-3">{v.sha256.slice(0, 12)}</span> },
    { key: "created", header: "Saved", hideBelow: "md", cell: (v) => <Timestamp iso={v.created_at} /> },
    { key: "actions", header: "", align: "right", cell: (v) => (
      <div className="flex justify-end gap-1.5">
        <Button onClick={() => setOpen(open === `${v.key}@${v.version}` ? null : `${v.key}@${v.version}`)}>{t(open === `${v.key}@${v.version}` ? "Hide text" : "View text")}</Button>
        <Button onClick={() => setEditing({ key: v.key, base: data.prompts.find((p) => p.key === v.key)?.latest_version ?? v.version, text: v.text ?? "" })}><T>New version from this</T></Button>
      </div>
    ) },
  ];
  const shown = rows.find((v) => `${v.key}@${v.version}` === open);
  return (
    <Card title="Prompts" subtitle="Stored prompt texts never change; a profile refers to a version. The shipped prompt is imported unchanged." padded={false}>
      <DataTable rows={rows} columns={columns} rowKey={(v) => `${v.key}@${v.version}`} dense sticky selected={open} />
      {shown && (
        <pre className="max-h-96 overflow-auto border-t border-line bg-surface-2 p-3 font-mono text-[11px] leading-relaxed text-ink-2 whitespace-pre-wrap" aria-label={t("Prompt text")}>{shown.text}</pre>
      )}
      {editing && (
        <form className="space-y-2 border-t border-line p-3 sm:p-4" aria-label={t("New prompt version")} onSubmit={(e) => {
          e.preventDefault();
          ask({
            title: "Save prompt version",
            detail: t("A new immutable version of {key} is stored. Profiles keep the versions they refer to.", { key: editing.key }),
            confirmLabel: "Save version",
            run: (r) => aiRegistry.savePrompt(editing.key, editing.base, r, editing.text),
            done: () => setEditing(null),
          });
        }}>
          <label className="block text-xs text-ink-3">{t("New version of {key}", { key: editing.key })}
            <textarea className={`${FIELD} font-mono text-[12px]`} rows={14} value={editing.text} onChange={(e) => setEditing({ ...editing, text: e.target.value })} />
          </label>
          <div className="flex gap-2">
            <Button type="submit" tone="primary" disabled={!editing.text.trim()}><T>Save version</T></Button>
            <Button onClick={() => setEditing(null)}><T>Cancel</T></Button>
          </div>
        </form>
      )}
    </Card>
  );
}
