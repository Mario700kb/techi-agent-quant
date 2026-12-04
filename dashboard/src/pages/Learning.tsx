// Learning (C2, OD-45): one monitoring interface for the existing learning services (development lessons, the lesson
// registry, improvement rounds and hypotheses, trial accounting, qualification). Improvements are made by the
// campaigns through the factory generator; nothing here starts one.
import { PageHeader } from "../components/ui";
import { LearningMonitor } from "./Research";

export function LearningPage() {
  return (
    <>
      <PageHeader title="Learning" description="What the research has learned: development lessons (tier D), reproduced (tier G) and restricted (tier X) observations, improvement rounds, hypotheses and their results. Monitoring only." />
      <LearningMonitor />
    </>
  );
}
