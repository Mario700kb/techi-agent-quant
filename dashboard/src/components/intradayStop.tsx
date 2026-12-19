// Intraday PAPER's own stops (OD-47): the counterpart of the stops on the Scalping panel. They act on Intraday PAPER only: Scalping,
// crypto and the global kill switch stay as they are. Stopping needs no password; resuming does. Nothing here reaches a broker.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTradeChart } from "../api/charts";
import { aiConfig } from "../api/client";
import { useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { errorText, useReauth } from "./reauth";
import { Badge, Button, Card, Modal, Notice, QueryView, Timestamp } from "./ui";

type Mode = "halt_new" | "flatten";

export function IntradayStopCard() {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const query = useTradeChart("intraday");
  const reauth = useReauth(false, [["charts", "intraday"]]);
  const [asked, setAsked] = useState<Mode | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const close = () => { setAsked(null); setError(null); };
  const stop = async (mode: Mode) => {
    setBusy(true);
    setError(null);
    try {
      await aiConfig.setIntradayHalt({}, true, mode, "stopped from the dashboard");
      await client.invalidateQueries({ queryKey: ["charts", "intraday"] });
      close();
    } catch (failure) {
      setError(errorText(failure, t, st));
    } finally {
      setBusy(false);
    }
  };
  const resume = () => reauth.ask({
    title: "Resume Intraday PAPER", confirmLabel: "Resume", danger: true,
    detail: t("New Intraday analyses and virtual positions become possible again. Scalping is not affected."),
    run: (r) => aiConfig.setIntradayHalt(r, false),
  });
  return (
    <Card title="Intraday PAPER controls" subtitle="These stops affect Intraday PAPER only. Scalping Experimental PAPER has its own.">
      <QueryView query={query}>{({ halt, positions }) => {
        if (!halt) return <Notice tone="warn" title="Stop state unknown">{t("This server does not report whether Intraday PAPER is stopped.")}</Notice>;
        const state = halt.own ?? halt.global;
        const closing = state?.mode === "flatten" && positions.some((p) => p.status === "open");
        return (
          <div className="space-y-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={halt.halted ? "bad" : "ok"}>{t(closing ? "Closing all positions" : halt.halted ? "Halted" : "Running")}</Badge>
              {halt.global && <Badge tone="bad">{t("The global kill switch is engaged")}</Badge>}
              {state && <span className="text-xs text-ink-3">{st(state.reason)} · <Timestamp iso={state.engaged_at} /></span>}
              <div className="ml-auto flex flex-wrap gap-2">
                {halt.own && <Button tone="primary" onClick={resume}>{t("Resume")}</Button>}
                <Button disabled={halt.own !== null} onClick={() => setAsked("halt_new")}>{t("Stop new entries")}</Button>
                <Button tone="danger" disabled={halt.own?.mode === "flatten"} onClick={() => setAsked("flatten")}>{t("Emergency stop")}</Button>
              </div>
            </div>
            {closing && <p className="text-xs text-ink-2">{t("Every open virtual position of Intraday PAPER is being closed at the next fresh quote of its terminal.")}</p>}
          </div>
        );
      }}</QueryView>
      {asked && (
        <Modal title={asked === "flatten" ? "Emergency stop of Intraday PAPER?" : "Stop new entries of Intraday PAPER?"} onClose={close}>
          <div className="space-y-3 text-sm">
            <p className="text-ink-2">{t(asked === "flatten"
              ? "No new analysis or virtual position starts, and the open Intraday position is closed at the next fresh quote of its terminal. Scalping keeps running."
              : "No new analysis or virtual position starts. An open Intraday position keeps its stop loss, take profit and time limit. Scalping keeps running.")}</p>
            {error && <p role="alert" className="text-xs text-rose-400">{error}</p>}
            <div className="flex justify-end gap-2">
              <Button onClick={close}>{t("Cancel")}</Button>
              <Button tone="danger" disabled={busy} onClick={() => void stop(asked)}>{t(asked === "flatten" ? "Emergency stop" : "Stop new entries")}</Button>
            </div>
          </div>
        </Modal>
      )}
      {reauth.dialog}
    </Card>
  );
}
