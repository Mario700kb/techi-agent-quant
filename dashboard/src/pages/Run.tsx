import { ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router";
import { useRun } from "../api/hooks";
import {
  ActionBadge,
  Card,
  ConfidenceBar,
  Grid,
  KeyValue,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatNumber, formatPercent, titleCase } from "../lib/format";
import { OutputsTable } from "./Agents";
import { Lifecycle } from "./Signals";

export function RunPage() {
  const { runId } = useParams();
  const query = useRun(runId);
  return (
    <>
      <PageHeader
        title="Analysis result"
        actions={<Link to="/agents" className="inline-flex items-center gap-1 text-xs text-accent hover:underline"><ArrowLeft className="size-3" /> Agents</Link>}
      />
      <QueryView query={query}>
        {({ run, outputs, fusion, signal, risk }) => (
          <div className="space-y-4">
            {run.data_origin === "fixture" && (
              <Notice tone="warn" title="FIXTURE data">Sample data seeded for UI development (maq-api fixtures seed). Not a real analysis.</Notice>
            )}
            <Grid className="lg:grid-cols-3">
              <Card title={`${run.instrument} · ${run.timeframe ?? DASH}`} subtitle={run.source_ref ?? run.source} actions={<OriginBadge origin={run.data_origin} />}>
                <KeyValue
                  items={[
                    ["Status", <StatusPill key="s" state={run.status} />],
                    ["Started", <Timestamp key="t" iso={run.started_at} relative={false} />],
                    ["Saved", <Timestamp key="c" iso={run.completed_at} relative={false} />],
                    ["Agents ok / failed", `${run.agents_ok} / ${run.agents_failed}`],
                    ["Error", run.error ?? DASH],
                  ]}
                />
              </Card>
              <Card title="Fusion decision">
                {fusion ? (
                  <KeyValue
                    items={[
                      ["Action", <ActionBadge key="a" action={fusion.action} />],
                      ["Agreement", formatPercent(fusion.agreement_ratio)],
                      ["Directional score", formatNumber(fusion.directional_score)],
                      ["Avg confidence", <ConfidenceBar key="c" value={fusion.average_confidence} />],
                      ["Regime", `${titleCase(fusion.regime)}${fusion.regime_ok === false ? " (no agreement)" : ""}`],
                    ]}
                  />
                ) : (
                  <p className="text-sm text-ink-3">No fusion decision: the cycle produced no usable agent signal.</p>
                )}
              </Card>
              <Card title="Risk and lifecycle">
                {signal ? (
                  <div className="space-y-3">
                    <KeyValue
                      items={[
                        ["Risk", <StatusPill key="r" state={signal.risk_outcome} />],
                        ["Final action", <ActionBadge key="f" action={signal.final_action} />],
                        ["Risk notes", risk?.notes?.notes?.length ? risk.notes.notes.join(", ") : DASH],
                      ]}
                    />
                    <Lifecycle signal={signal} />
                  </div>
                ) : (
                  <p className="text-sm text-ink-3">No signal for this run.</p>
                )}
              </Card>
            </Grid>
            <Card title="Agent results" subtitle="Each research agent's recommendation for this run" padded={false}>
              <OutputsTable outputs={outputs} />
            </Card>
          </div>
        )}
      </QueryView>
    </>
  );
}
