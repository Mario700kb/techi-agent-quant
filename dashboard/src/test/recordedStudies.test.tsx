import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import type { RecordedStudies } from "../api/types";
import { RecordedStudiesCard } from "../components/researchViews";
import { mockApi } from "./render";

afterEach(() => vi.unstubAllGlobals());

const row = { class: "study", date: "2026-12-29", family: "scalping", status_text: "NO-GO", instrument: "XAUUSD", timeframes: ["M1"] };
const answer: RecordedStudies = {
  format: "techi-knowledge-page/1",
  records: [
    { ...row, id: "scalping.t1-tick-order", title: "The order of the ticks", status: "NO_GO", reason_class: "no_edge_before_costs" },
    { ...row, id: "macro.surprise", title: "Economic surprise", status: "UNTESTED", reason_class: "not_measured", instrument: null, timeframes: [] },
  ],
  families: [{ key: "tick-order", title: "The order of the ticks as an entry", state: "closed", decision: "OD-62: closed", reopens_with: "nothing on these ticks", records: ["scalping.t1-tick-order"] }],
};

it("shows verdict and reason of each study, and filters them", async () => {
  mockApi({ "research/knowledge": answer } as never);
  render(<QueryClientProvider client={new QueryClient()}><RecordedStudiesCard /></QueryClientProvider>);
  const table = await screen.findByRole("table");
  expect(within(table).getByText("NO-GO")).toBeTruthy();
  expect(within(table).getByText("no advantage shown before costs")).toBeTruthy();
  expect(screen.getByText("OD-62: closed")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Not measured/ }));
  expect(screen.queryByText("The order of the ticks")).toBeNull();
  expect(screen.getByText("Economic surprise")).toBeTruthy();
});
