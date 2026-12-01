// Multi-terminal view (MT-1..MT-4 foundations): every terminal's identity, health and exposure, read only.
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { TerminalView } from "../api/types";
import { Badge, Card, DataTable, KeyValue, QueryView } from "./ui";
import { DASH, formatNumber } from "../lib/format";
import { useT } from "../lib/i18n";
import type { Tone } from "../lib/status";

const IDENTITY: Record<TerminalView["identity"]["status"], { tone: Tone; label: string }> = {
  verified: { tone: "ok", label: "Identity verified" },
  mismatch: { tone: "bad", label: "Account mismatch" },
  unobserved: { tone: "warn", label: "Not observed" },
  unbound: { tone: "warn", label: "No account bound" },
  not_installed: { tone: "neutral", label: "Not installed" },
  rejected: { tone: "bad", label: "Rejected (not DEMO)" },
};

export function TerminalsCard() {
  const t = useT();
  const query = useQuery({ queryKey: ["terminals"], queryFn: api.terminals, refetchInterval: useRefresh() });
  return (
    <Card title="Terminals and accounts" subtitle={t("Each terminal's account, verified identity and live exposure. Read only: no routing or order from here.")}>
      <QueryView query={query}>{(data) => (
        <div className="space-y-3">
          <DataTable<TerminalView> rows={data.terminals} rowKey={(r) => r.terminal_id} columns={[
            { key: "terminal", header: "Terminal", cell: (r) => <span><code className="text-xs">{r.terminal_id}</code> {t(r.label)}</span> },
            { key: "account", header: "Account", cell: (r) => (r.binding ? `${r.binding.server} ${r.binding.login_masked ?? ""}` : DASH) },
            { key: "identity", header: "Identity", cell: (r) => <Badge tone={IDENTITY[r.identity.status].tone} title={r.identity.detail}>{t(IDENTITY[r.identity.status].label)}</Badge> },
            { key: "connection", header: "Connection", cell: (r) => r.health.connection ?? DASH },
            { key: "positions", header: "Positions", align: "right", cell: (r) => (r.exposure ? r.exposure.positions : DASH) },
            { key: "magics", header: "Magic numbers", hideBelow: "lg", cell: (r) => (r.exposure?.magics.length ? r.exposure.magics.join(", ") : DASH) },
          ]} />
          <KeyValue items={[
            [t("Central exposure"), Object.entries(data.central_exposure.by_symbol).map(([s, v]) => `${s} ${formatNumber(v.long - v.short, 2)} lots`).join(" · ") || DASH],
            [t("Exposure complete"), data.central_exposure.complete ? t("yes") : t("no: a terminal has no verified data")],
            [t("Default route"), data.routing.implicit_route ?? t("none ({reason})", { reason: data.routing.implicit_refusal ?? DASH })],
          ]} />
        </div>
      )}</QueryView>
    </Card>
  );
}
