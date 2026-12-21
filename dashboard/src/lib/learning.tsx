// The research learning record (every stored result, its lessons and the trial accounting). The server computes it for 40 s and more in the process that
// also runs the trading engines, so no page reads it by itself: the operator asks for it once, and every page of this tab then uses the same answer.
import { useQuery } from "@tanstack/react-query";
import { useSyncExternalStore, type ReactNode } from "react";
import { api } from "../api/client";
import { oneByOne } from "../api/hooks";
import type { ResearchLearning } from "../api/types";
import { Button, ErrorState, Loading } from "../components/ui";
import { useT } from "./i18n";

let asked = false;
const listeners = new Set<() => void>();
export function askForLearning(on = true): void { asked = on; listeners.forEach((tell) => tell()); }
const subscribe = (tell: () => void) => { listeners.add(tell); return () => { listeners.delete(tell); }; };
const wanted = () => asked;

/** Read once asked for; until then neither pending work nor an empty result. */
export function useLearning() {
  const on = useSyncExternalStore(subscribe, wanted);
  return { ...useQuery({ queryKey: ["research-learning"], queryFn: ({ signal }) => oneByOne(api.researchLearning, signal), enabled: on }), asked: on };
}

/** The question, the wait, the failure or the content. */
export function LearningGate({ children, compact = false }: { children: (l: ResearchLearning) => ReactNode; compact?: boolean }) {
  const t = useT();
  const query = useLearning();
  if (query.data) return <>{children(query.data)}</>;
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  if (query.asked) return <Loading label="Reading every stored result, about a minute" />;
  return (
    <div className={compact ? "grid justify-items-start gap-3 p-4" : "grid justify-items-center gap-3 px-4 py-8 text-center"}>
      <p className="max-w-xl text-[13px] text-ink-3">{t("The server computes this record from every stored result for about a minute, in the process that also runs the trading engines. It is read only when you ask.")}</p>
      <Button onClick={() => askForLearning()}>{t("Read the research record")}</Button>
    </div>
  );
}
