// Settings › Scalping configuration (Figma V3.1): the values of the next activation. A running experiment keeps the configuration it started with.
import { useScalping } from "../api/scalping";
import { ConfigForm } from "../components/scalping";
import { PageHeader, QueryView } from "../components/ui";

export function ScalpingSettingsPage() {
  const query = useScalping(15_000);
  return (
    <>
      <PageHeader title="Scalping configuration" />
      <QueryView query={query}>{(view) => <ConfigForm key={view.config.version} view={view} locked={view.status === "running" || view.active.length > 0 || view.closing_all} />}</QueryView>
    </>
  );
}
