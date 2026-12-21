// Installable app (PWA): install button, manifest, and a service worker that never touches data.
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const PUBLIC = resolve(__dirname, "../../public");

describe("installable app", () => {
  it("offers Install app only when the browser allows it, and hands the prompt to the browser", async () => {
    mockApi(scenarios.loaded);
    renderApp("/settings");
    await screen.findByText("Install the app");
    expect(screen.queryByRole("button", { name: "Install app" })).toBeNull();

    const prompt = vi.fn(async () => undefined);
    const event = Object.assign(new Event("beforeinstallprompt", { cancelable: true }), {
      prompt,
      userChoice: Promise.resolve({ outcome: "accepted" as const }),
    });
    act(() => void window.dispatchEvent(event));
    expect(event.defaultPrevented).toBe(true); // our button, not the mini-infobar

    const buttons = await screen.findAllByRole("button", { name: "Install app" });
    await userEvent.click(buttons[0]!);
    expect(prompt).toHaveBeenCalledOnce();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Install app" })).toBeNull());
  });

  it("uses the TECHI logo in the sidebar", async () => {
    mockApi(scenarios.loaded);
    renderApp("/");
    await screen.findAllByText("TECHI Quant");
    expect(document.querySelectorAll('aside svg[data-logo="techi"]').length).toBeGreaterThan(0);
  });

  it("ships a manifest with installable icons", () => {
    const manifest = JSON.parse(readFileSync(resolve(PUBLIC, "manifest.json"), "utf8"));
    expect(manifest.display).toBe("standalone");
    expect(manifest.start_url).toBe("/");
    const sizes = manifest.icons.map((i: { sizes: string; purpose: string }) => `${i.sizes}/${i.purpose}`);
    expect(sizes).toEqual(expect.arrayContaining(["192x192/any", "512x512/any", "512x512/maskable"]));
    for (const icon of manifest.icons) expect(() => readFileSync(resolve(PUBLIC, icon.src.slice(1)))).not.toThrow();
  });

  it("has a service worker that intercepts only page navigations and never the API", () => {
    const sw = readFileSync(resolve(PUBLIC, "sw.js"), "utf8");
    expect(sw).toContain('request.mode !== "navigate"');
    expect(sw).toContain('url.pathname.startsWith("/api/")');
    expect(sw).not.toMatch(/cache\.put|caches\.match\(request\)/); // no data is ever stored or served from cache
  });
});
