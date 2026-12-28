// Intraday PAPER's own stops (OD-47): the counterpart of the stops on the Scalping panel. They act on Intraday PAPER only: Scalping,
// crypto and the global kill switch stay as they are. Stopping needs no password; resuming does. Nothing here reaches a broker.
// The state shown is the server's last answer. One that could not be refreshed is shown as unknown, never as running, and the stops
// stay usable without it.
import { useQueryClient } from "@tanstack/react-query";
import { Icon } from "./icons";
import { StopScope } from "./StopScope";
import { useState } from "react";
import { useTradeChart, type IntradayHalt, type TradeChartView } from "../api/charts";
import { aiConfig } from "../api/client";
import { useSignalPaper } from "../api/hooks";
import type { Reauth } from "../api/types";
import { useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { errorText, useReauth } from "./reauth";
import { Badge, Button, Modal, Notice, Timestamp } from "./ui";

type Mode = "halt_new" | "flatten";
const KEY = ["charts", "intraday"];

/** What the engine's header says about its stops: null while nothing stops it. */
export function useIntradayHalt(query: ReturnType<typeof useTradeChart>): { halted: boolean; words: string | null } {
  const t = useT();
  const st = useServerText();
  const halt = query.data?.halt;
  const stale = query.isError || query.fetchStatus === "paused";
  if (!query.data) return { halted: false, words: stale ? t("Stop state unknown") : null };
  if (halt?.halted) {
    const by = halt.own ?? halt.global;
    const closing = (halt.own?.mode === "flatten" || halt.global?.mode === "flatten") && query.data.positions.some((p) => p.status === "open");
    return { halted: true, words: `${t(closing ? "Closing all positions" : halt.own ? "Halted" : "Entries refused: global kill switch engaged")}${by ? ` · ${st(by.reason)}` : ""}` };
  }
  return { halted: false, words: stale ? t("Stop state unknown") : null };
}

/** The state of the stops and the two stops, wherever they are shown. */
export function IntradayStops({ everyMs = 5000, compact = false, named = false }: { everyMs?: number; /** Only the controls while it simply runs (the engine's header names its state). */ compact?: boolean; /** On a page with the stops of another engine: say whose they are. */ named?: boolean }) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const query = useTradeChart("intraday", everyMs);
  const reauth = useReauth(false, [KEY]);
  const [asked, setAsked] = useState<Mode | null>(null);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<IntradayHalt | null>(null); // the server's answer to the last change, for a page without any read
  const [error, setError] = useState<string | null>(null);
  const close = () => { if (!busy) { setAsked(null); setError(null); } }; // a request on its way keeps its dialog, so its failure is seen
  /** Sends the change and shows the server's own answer at once, whether or not the next read works. */
  const change = async (auth: Reauth, halted: boolean, mode: Mode, reason = "") => {
    const halt: IntradayHalt = await aiConfig.setIntradayHalt(auth, halted, mode, reason);
    setAnswer(halt);
    await client.cancelQueries({ queryKey: KEY }); // a read that began before the change must not bring the old state back
    client.setQueryData<TradeChartView>(KEY, (old) => (old ? { ...old, halt, status: halt.halted ? "halted" : "running", status_reason: null } : old));
    void client.invalidateQueries({ queryKey: KEY });
  };
  const stop = async (mode: Mode) => {
    setBusy(true);
    setError(null);
    try {
      await change({}, true, mode, "stopped from the dashboard");
      setAsked(null);
    } catch (failure) {
      setError(errorText(failure, t, st));
    } finally {
      setBusy(false);
    }
  };
  const resume = () => reauth.ask({
    title: "Resume Intraday PAPER", confirmLabel: "Resume", danger: true,
    detail: t("New Intraday analyses and virtual positions become possible again. A position that is not closed yet stays open. Scalping is not affected."),
    run: (auth) => change(auth, false, "halt_new"),
  });
  const halt = query.data ? query.data.halt ?? answer : answer;
  const stale = query.isError || query.fetchStatus === "paused"; // paused: the browser is offline
  const known = halt !== null && !(stale && !halt.halted); // an old "running" proves nothing; an old stop is still worth showing
  const state = halt?.own ?? halt?.global ?? null;
  const flatten = halt?.own?.mode === "flatten" || halt?.global?.mode === "flatten";
  const ledger = useSignalPaper(); // every instrument: the stop closes all of them, the chart lists XAUUSD only
  const openCount = ledger.data && !ledger.isError ? ledger.data.open.length : null;
  const closing = flatten && ((openCount ?? 0) > 0 || (query.data?.positions ?? []).some((p) => p.status === "open"));
  return (
    <>
      <div data-keep="stop" className="space-y-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          {query.isPending && !halt && query.fetchStatus !== "paused" ? !compact && <Badge tone="neutral">{t("Loading")}</Badge>
            : !(compact && known && !halt.halted) && <Badge tone={!known ? "warn" : halt.halted ? "bad" : "ok"}>{t(!known ? "Unknown" : closing ? "Closing all positions" : halt.halted ? "Halted" : "Running")}</Badge>}
          {halt?.global && <Badge tone="bad">{t("The global kill switch is engaged")}</Badge>}
          {state && <span className="text-xs text-ink-3">{st(state.reason)} · <Timestamp iso={state.engaged_at} /></span>}
          <div className="flex flex-wrap items-center gap-2 max-sm:grid max-sm:w-full max-sm:grid-cols-2 sm:ml-auto [&>button:last-child]:max-sm:col-span-2">
            {named && <span className="text-sm font-medium text-ink max-sm:col-span-2">{t("Intraday")}</span>}
            {halt?.own && <Button size="lg" onClick={resume}>{t("Resume")}</Button>}
            <Button size="lg" disabled={Boolean(halt?.own)} onClick={() => setAsked("halt_new")} label={named ? t("Stop new entries: {engine}", { engine: "Intraday" }) : undefined}><Icon name="pause" size={16} />{t("Stop new entries")}</Button>
            <i className="mx-2 hidden h-10 w-px bg-line sm:block" aria-hidden />
            <Button size="lg" tone="danger" disabled={halt?.own?.mode === "flatten"} onClick={() => setAsked("flatten")} label={named ? t("Emergency stop: {engine}", { engine: "Intraday" }) : undefined}><Icon name="stop" size={16} />{t("Emergency stop")}</Button>
          </div>
        </div>
        {!known && (!query.isPending || stale) && <Notice tone="warn" title="Stop state unknown">{t("It could not be read whether Intraday PAPER is stopped. Both stops still work.")}</Notice>}
        {closing && <p className="text-xs text-ink-2">{t("Every open virtual position of Intraday PAPER is being closed at the next fresh quote of its terminal.")}</p>}
      </div>
      {asked && (
        <Modal title={asked === "flatten" ? "Emergency stop of Intraday PAPER?" : "Stop new entries of Intraday PAPER?"} onClose={close}>
          <div className="space-y-3 text-sm">
            <StopScope items={[
              ["Stops", "Intraday PAPER"], ["Keeps running", `${t("Scalping Experimental PAPER")}, ${t("Crypto PAPER")}`],
              ["Open positions", openCount === null ? "unknown" : openCount === 0 ? "none open" : t(asked === "flatten" ? "{n} closed at the next fresh quote of its terminal" : "{n} kept with their stop, target and time limit", { n: openCount })],
              ["After the stop", "Resume asks for your password and authenticator code."],
            ]} />
            <p className="text-ink-2">{t(asked === "flatten"
              ? "No new analysis or virtual position starts, and the open Intraday position is closed at the next fresh quote of its terminal. Scalping keeps running."
              : "No new analysis or virtual position starts. An open Intraday position keeps its stop loss, take profit and time limit. Scalping keeps running.")}</p>
            {error && <p role="alert" className="text-xs text-rose-400">{error}</p>}
            <div className="flex justify-end gap-2">
              <Button disabled={busy} onClick={close}>{t("Cancel")}</Button>
              <Button tone="danger" disabled={busy} onClick={() => void stop(asked)}>{t(asked === "flatten" ? "Emergency stop" : "Stop new entries")}</Button>
            </div>
          </div>
        </Modal>
      )}
      {reauth.dialog}
    </>
  );
}
