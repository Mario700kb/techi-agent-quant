// Learning (C2, OD-45): one monitoring interface for the existing learning services (development lessons, the lesson
// registry, improvement rounds and hypotheses, trial accounting, qualification). Improvements are made by the
// campaigns through the factory generator; nothing here starts one.
// F9: the monitor is the Learning tab of the Strategy lifecycle (/strategies?tab=learning); /learning links redirect
// there (other query parameters are kept).
import { Navigate, useSearchParams } from "react-router";
import { PageHeader } from "../components/ui";
import { LearningMonitor } from "./Research";

export function LearningPage() {
  const [params] = useSearchParams();
  const next = new URLSearchParams(params);
  next.set("tab", "learning");
  return <Navigate to={`/strategies?${next.toString()}`} replace />;
}

/** The Learning tab of the Strategy Manager. */
export function LearningPanel() {
  return (
    <>
      <PageHeader title="Learning" description="What the research has learned: development lessons (tier D), reproduced (tier G) and restricted (tier X) observations, improvement rounds, hypotheses and their results. Monitoring only." />
      <LearningMonitor />
    </>
  );
}
