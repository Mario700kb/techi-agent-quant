// How the tests of the AI Assistant answer its routes, open its drawer and choose the width of the window.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, vi } from "vitest";
import { json, mockApi, scenarios, type FetchCall, type Scenario } from "./render";

export type Handler = (body: any) => Response; // eslint-disable-line @typescript-eslint/no-explicit-any
/** The scenario of the dashboard, the assistant's GET routes, and an answer per ``METHOD path`` for its writes. */
export function serve(routes: Record<string, unknown>, writes: Record<string, Handler> = {}, scenario: Scenario = scenarios.loaded) {
  const { calls, fetchMock } = mockApi(scenario, routes);
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1/assistant/", "");
    const write = writes[`${init?.method ?? "GET"} ${path}`];
    if (!write) return fetchMock(input, init);
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method: init?.method ?? "GET", url: `/api/v1/assistant/${path}`, body, headers: {} });
    return write(body);
  });
  return calls;
}
export const of = (calls: FetchCall[], method: string, path: string) => calls.filter((c) => c.method === method && c.url.split("?")[0] === `/api/v1/assistant/${path}`);
export const refused = (status: number, error: string): Handler => () => json({ error, field: null, message: `server: ${error}` }, status);

export const button = () => screen.findByTestId("assistant-button");
export const panel = () => document.getElementById("assistant-panel");
export async function open() {
  await userEvent.click(await button());
  await waitFor(() => expect(panel()?.querySelector("h2")).not.toBeNull());
  await screen.findByRole("textbox", { name: "Message" });
  return within(panel()!);
}
export async function openChat() {
  const p = await open();
  await userEvent.click(p.getByRole("button", { name: "History" }));
  await userEvent.click(await p.findByRole("button", { name: /^Breakout ideas/ }));
  await p.findByText("Two ideas were tested.");
  return p;
}
/** A section of the drawer; its name carries a count. */
export async function section(name: "Tasks" | "Recommendations" | "Chat") {
  const p = await open();
  await userEvent.click(p.getByRole("button", { name: new RegExp(`^${name}`) }));
  return p;
}
/** A window of this width: jsdom has none. */
export const width = (px: number) => vi.stubGlobal("matchMedia", (query: string) => ({
  matches: px <= Number(/max-width: (\d+)px/.exec(query)?.[1] ?? 0), addEventListener: () => undefined, removeEventListener: () => undefined }));
