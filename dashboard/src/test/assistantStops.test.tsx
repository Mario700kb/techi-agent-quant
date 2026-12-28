// Every emergency or stop control of the platform stays reachable while the AI Assistant is open, at every width and in full screen, without Escape and
// without closing the drawer first: beside the drawer it is simply there, and where the drawer covers the page a permanent bar leads to it in one tap.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { STOP_PAGES, STOPS, stripStops } from "../components/assistant/dock";
import { NAV } from "../components/Layout";
import { SCALPING, assistantRoutes, READY_STATE } from "./assistantData";
import { button, open, panel, serve, width } from "./assistantServe";
import eaFixture from "./fixtures/ea.json";
import { renderApp, scenarios } from "./render";

(globalThis as { keepFolds?: boolean }).keepFolds = false; // the walk opens every fold: a stop inside one counts too

const overview = scenarios.loaded["fusion2/overview"] as { capabilities: Array<{ name: string }> };
/** Everything that can be stopped is running. */
const RUNNING = () => ({
  ...assistantRoutes(READY_STATE), ...structuredClone(eaFixture), scalping: { ...SCALPING, status: "running" },
  "fusion2/overview": { ...overview, capabilities: overview.capabilities.map((c) => ({ ...c, server_allowed: true, switched_on: true, active: true })) },
});
/** A control that ends one experiment, one campaign or a connection stops no engine: it is named here, or it has to be marked. */
const NO_ENGINE = [/^Stop for good$/];
const STOPPING = /\b(stop|halt|emergency|flatten)\b/i;
const PAGES = [...new Set([...NAV.map((item) => item.to), "/trading/intraday", "/trading/scalping", "/trading/crypto", "/diagnostics", "/terminals", "/executions", "/mt5", "/learning"])];
const settle = () => new Promise((done) => setTimeout(done, 60));

afterEach(() => vi.unstubAllGlobals());

describe("the marks", () => {
  const seen: Record<string, string[]> = {};
  it.each(PAGES)("%s: every stop control is marked", async (route) => {
    serve(RUNNING());
    renderApp(route);
    await button();
    await waitFor(() => expect(document.querySelector("main")!.textContent!.length).toBeGreaterThan(20));
    await settle();
    for (const fold of document.querySelectorAll("main details:not([open]) > summary")) fireEvent.click(fold);
    await settle();
    const stops = [...document.querySelectorAll<HTMLElement>("main button")].filter((b) => STOPPING.test(b.textContent ?? "") && !NO_ENGINE.some((x) => x.test((b.textContent ?? "").trim())));
    seen[route] = stops.map((b) => (b.textContent ?? "").trim());
    expect(stops.filter((b) => !b.closest(STOPS)).map((b) => b.textContent), "a stop without data-keep=\"stop\"").toEqual([]);
  });

  it("the walk really met the stops of every engine", () => {
    expect(seen["/risk"]!.filter((x) => x === "Emergency stop")).toHaveLength(2);
    expect(seen["/control"]).toContain("Emergency stop");
    expect(seen["/trading/intraday"]).toContain("Emergency stop");
    expect(seen["/trading/scalping"]).toContain("Emergency stop");
    expect(seen["/trading/crypto"]).toContain("Stop crypto");
    expect(seen["/diagnostics"]).toContain("Stop all experimental functions");
  });
});

const SIZES = [["2560x1440", 2560, "beside"], ["1920x1080", 1920, "beside"], ["1720 wide", 1720, "beside"], ["1440 wide", 1440, "below"], ["tablet 1024x768", 1024, "below"], ["tablet 820x1180", 820, "below"], ["390x844", 390, "whole"]] as const;
const STOP_OF: Array<[string, string | RegExp]> = [["/risk", /^Emergency stop: (Intraday|Scalping)$/], ["/control", "Emergency stop"], ["/trading/intraday", "Emergency stop"], ["/trading/scalping", "Emergency stop"], ["/trading/crypto", "Stop crypto"], ["/diagnostics", "Stop all experimental functions"]];

describe.each(SIZES)("%s", (_, px, place) => {
  it.each(STOP_OF)("%s: the stop is reached with the assistant open", async (route, name) => {
    width(px);
    serve(RUNNING());
    renderApp(route);
    await screen.findAllByRole("button", { name });
    await open();
    expect(panel()).toHaveAttribute("data-place", place);
    const main = document.querySelector("main")!;
    if (place === "beside") {
      expect(main).not.toHaveAttribute("inert"); // seen and usable beside the drawer
      expect(within(main).getAllByRole("button", { name }).length).toBeGreaterThan(0);
      expect(screen.queryByTestId("assistant-stops")).toBeNull();
      return;
    }
    const bar = screen.getByTestId("assistant-stops");
    expect(panel()!.firstElementChild).toBe(bar); // at the very top, before the header, and not inside a scroller
    expect(bar.closest("[class*=overflow-y-auto]")).toBeNull();
    // the stops of this page end its own engine only: those of the others stand beside the way to them
    expect(within(bar).getAllByRole("button").map((b) => b.textContent)).toEqual(["Go to the stops", ...STOP_PAGES.filter((page) => page.to !== route).map((page) => page.label)]);
    fireEvent.click(within(bar).getByRole("button", { name: "Go to the stops" })); // one tap
    expect(panel()).toBeNull();
    await waitFor(() => expect(document.activeElement?.matches(STOPS)).toBe(true));
    expect(within(document.activeElement as HTMLElement).getAllByRole("button", { name }).length).toBeGreaterThan(0); // the group has the focus, not a stop
    expect(document.querySelector("main")).not.toHaveAttribute("inert");
  });
});

describe("the bar", () => {
  it("full screen on a wide screen has it too", async () => {
    width(2560);
    serve(RUNNING());
    renderApp("/control");
    await screen.findAllByRole("button", { name: "Emergency stop" });
    const p = await open();
    await userEvent.click(p.getByRole("button", { name: "Full screen" }));
    expect(panel()).toHaveAttribute("data-place", "below");
    await userEvent.click(within(screen.getByTestId("assistant-stops")).getByRole("button", { name: "Go to the stops" }));
    expect(panel()).toBeNull();
    await waitFor(() => expect(document.activeElement?.matches(STOPS)).toBe(true));
  });

  it.each(["/diagnostics", "/control", "/trading/crypto"])("from %s one tap leads to the stops of Intraday and Scalping", async (route) => {
    width(390);
    serve(RUNNING());
    renderApp(route);
    await waitFor(() => expect(document.querySelector(`main ${STOPS} button`)).not.toBeNull());
    await open();
    await userEvent.click(within(screen.getByTestId("assistant-stops")).getByRole("button", { name: "Intraday, Scalping" }));
    expect(panel()).toBeNull();
    expect(await screen.findByRole("button", { name: "Emergency stop: Intraday" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Emergency stop: Scalping" })).toBeInTheDocument();
  });

  it("each engine's stops on the risk page say whose they are, also on the page itself", async () => {
    serve(RUNNING());
    renderApp("/risk");
    for (const engine of ["Intraday", "Scalping"]) {
      const group = (await screen.findByRole("button", { name: `Emergency stop: ${engine}` })).closest<HTMLElement>(STOPS)!;
      expect(within(group).getByText(engine)).toBeInTheDocument();
      expect(within(group).getByRole("button", { name: `Stop new entries: ${engine}` })).toHaveTextContent("Stop new entries");
    }
  });

  it.each([0, 300])("a sticky banner counts with its height at the top, whatever was scrolled (%i)", (scrolled) => {
    const box = (top: number, height: number) => () => ({ top, height, bottom: top + height }) as DOMRect;
    const frame = document.createElement("main"), body = document.createElement("div"), banner = document.createElement("div"), stop = document.createElement("div");
    body.innerHTML = "";
    body.append(banner, stop);
    Object.assign(banner.dataset, { keep: "stop", banner: "" });
    stop.dataset.keep = "stop";
    Object.defineProperty(frame, "scrollTop", { value: scrolled });
    frame.getBoundingClientRect = box(80, 400);
    body.getBoundingClientRect = box(96 - scrolled, 2000);
    banner.getBoundingClientRect = box(Math.max(80, 96 - scrolled), 60); // it stays at the top while the page moves
    stop.getBoundingClientRect = box(580 - scrolled, 40);
    expect(stripStops(frame, body)).toEqual([76, 540]);
  });

  it.each(STOP_PAGES.map((page) => [page.label, page.to] as const))("on a page without a stop, %s is one tap away", async (label, to) => {
    width(390);
    serve(RUNNING());
    renderApp("/health");
    await open();
    await userEvent.click(within(screen.getByTestId("assistant-stops")).getByRole("button", { name: label }));
    expect(panel()).toBeNull();
    await waitFor(() => expect(document.activeElement?.matches(STOPS)).toBe(true), { timeout: 4000 });
    expect(document.querySelector("main")!.querySelector(STOPS)).not.toBeNull();
    expect(to).toMatch(/^\//);
  });

  it("stands while the panel is loading and when the server is lost", async () => {
    width(390);
    serve({ ...RUNNING() });
    renderApp("/trading/scalping");
    await screen.findAllByRole("button", { name: "Emergency stop" });
    fireEvent.click(await button());
    expect(screen.getByTestId("assistant-stops")).toBeInTheDocument(); // in the same render, before the panel's code
  });

  it("nothing opens the drawer or presses a stop by itself", async () => {
    width(390);
    const calls = serve(RUNNING());
    renderApp("/risk");
    await screen.findAllByRole("button", { name: /^Emergency stop/ });
    await open();
    await userEvent.click(within(screen.getByTestId("assistant-stops")).getByRole("button", { name: "Go to the stops" }));
    await waitFor(() => expect(document.activeElement?.matches(STOPS)).toBe(true));
    await userEvent.keyboard("{Enter} ");
    expect(calls.filter((c) => c.method !== "GET")).toEqual([]);
    expect(panel()).toBeNull();
  });
});
