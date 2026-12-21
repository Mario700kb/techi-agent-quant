// Intraday PAPER's own stops (OD-47): the counterpart of the stops on the Scalping panel. They act on Intraday PAPER only: Scalping,
// crypto and the global kill switch stay as they are. Stopping needs no password; resuming does. Nothing here reaches a broker.
// The state shown is the server's last answer. One that could not be refreshed is shown as unknown, never as running, and the stops
// stay usable without it.
import { useQueryClient } from "@tanstack/react-query";
import { OctagonMinus, Pause } from "lucide-react";
import { useState } from "react";
import { useTradeChart, type IntradayHalt, type TradeChartView } from "../api/charts";
import { aiConfig } from "../api/client";
import type { Reauth } from "../api/types";
import { useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { errorText, useReauth } from "./reauth";
import { Badge, Button, Card, Modal, Notice, Timestamp } from "./ui";

type Mode = "halt_new" | "flatten";
const KEY = ["charts", "intraday"];

export function IntradayStopCard() {
  return (
    <Card title="Intraday PAPER controls" subtitle="These stops affect Intraday PAPER only. Scalping Experimental PAPER has its own.">
      <IntradayStops />
    </Card>
  );
}

/** The state of the stops and the two stops, wherever they are shown. */
export function IntradayStops({ everyMs = 5000 }: { everyMs?: number }) {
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
  const closing = flatten && (query.data?.positions ?? []).some((p) => p.status === "open");
  return (
    <>
      <div className="space-y-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          {query.isPending && !halt && query.fetchStatus !== "paused" ? <Badge tone="neutral">{t("Loading")}</Badge>
            : <Badge tone={!known ? "warn" : halt.halted ? "bad" : "ok"}>{t(!known ? "Unknown" : closing ? "Closing all positions" : halt.halted ? "Halted" : "Running")}</Badge>}
          {halt?.global && <Badge tone="bad">{t("The global kill switch is engaged")}</Badge>}
          {state && <span className="text-xs text-ink-3">{st(state.reason)} · <Timestamp iso={state.engaged_at} /></span>}
          <div className="ml-auto flex flex-wrap gap-2">
            {halt?.own && <Button tone="primary" onClick={resume}>{t("Resume")}</Button>}
            <Button disabled={Boolean(halt?.own)} onClick={() => setAsked("halt_new")}><Pause className="size-4" aria-hidden />{t("Stop new entries")}</Button>
            <Button tone="danger" disabled={halt?.own?.mode === "flatten"} onClick={() => setAsked("flatten")}><OctagonMinus className="size-4" aria-hidden />{t("Emergency stop")}</Button>
          </div>
        </div>
        {!known && (!query.isPending || stale) && <Notice tone="warn" title="Stop state unknown">{t("It could not be read whether Intraday PAPER is stopped. Both stops still work.")}</Notice>}
        {closing && <p className="text-xs text-ink-2">{t("Every open virtual position of Intraday PAPER is being closed at the next fresh quote of its terminal.")}</p>}
      </div>
      {asked && (
        <Modal title={asked === "flatten" ? "Emergency stop of Intraday PAPER?" : "Stop new entries of Intraday PAPER?"} onClose={close}>
          <div className="space-y-3 text-sm">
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
