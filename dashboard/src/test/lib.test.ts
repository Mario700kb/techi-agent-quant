import { describe, expect, it } from "vitest";
import { buildQuery } from "../api/client";
import { DASH, formatDuration, formatMoney, formatPercent, formatPrice, formatSigned, relativeTime } from "../lib/format";
import { actionTone } from "../lib/preferences";
import { originStyle, statusStyle } from "../lib/status";

describe("format", () => {
  it("never turns unknown into zero", () => {
    for (const fn of [formatMoney, formatPercent, formatSigned, formatDuration] as Array<(v: null) => string>) {
      expect(fn(null)).toBe(DASH);
    }
    expect(formatPrice(undefined, "EURUSD")).toBe(DASH);
    expect(relativeTime(null)).toBe(DASH);
  });

  it("uses each instrument's price precision", () => {
    expect(formatPrice(1.085, "EURUSD")).toBe("1.08500");
    expect(formatPrice(150.1, "USDJPY")).toBe("150.100");
    expect(formatPrice(2650.1, "XAUUSD")).toBe("2,650.10");
  });

  it("formats signs, percents and durations", () => {
    expect(formatSigned(12.5)).toBe("+12.50");
    expect(formatSigned(-3)).toBe("−3.00");
    expect(formatPercent(0.755)).toBe("76%");
    expect(formatDuration(3725)).toBe("1h 2m");
    expect(relativeTime(new Date(Date.now() - 120_000).toISOString())).toBe("2m ago");
  });
});

describe("status vocabulary", () => {
  it.each([
    ["connected", "ok"], ["disconnected", "bad"], ["stale", "warn"], ["error", "bad"], ["not_configured", "neutral"],
    ["approved", "ok"], ["rejected", "bad"], ["timeout", "warn"], ["never_run", "info"], ["critical", "bad"],
  ])("%s -> %s", (state, tone) => {
    expect(statusStyle(state).tone).toBe(tone);
  });

  it("labels every data origin", () => {
    expect(originStyle("demo").label).toBe("DEMO");
    expect(originStyle("paper").label).toBe("PAPER");
    expect(originStyle("fixture").label).toBe("FIXTURE");
    expect(originStyle("real").label).toMatch(/READ-ONLY/);
    expect(originStyle(null).label).toBe("UNAVAILABLE");
  });

  it("follows the chosen up/down colour convention", () => {
    expect(actionTone("BUY", "green_up")).toMatch(/emerald/);
    expect(actionTone("BUY", "red_up")).toMatch(/rose/);
    expect(actionTone("SELL", "colorblind")).toMatch(/orange/);
    expect(actionTone("HOLD", "green_up")).toBe("text-ink-2");
  });
});

describe("api client", () => {
  it("drops empty filters from the query string", () => {
    expect(buildQuery({ instrument: "EURUSD", agent: "", outcome: undefined, limit: 25, offset: 0 })).toBe("?instrument=EURUSD&limit=25&offset=0");
    expect(buildQuery({})).toBe("");
  });

  it("exposes no order-placing call", async () => {
    const { api } = await import("../api/client");
    expect(Object.keys(api).filter((k) => /order|submit|execute|close|modify|cancel|flatten/i.test(k))).toEqual([]);
  });
});

describe("live updates (2026-11-22)", () => {
  it("refetches everything only when the data changed, the broker views after a broker poll", async () => {
    const { refetchFor, isMarketQuery } = await import("../api/hooks");
    expect(refetchFor(null, null, { version: 3, market: 10 })).toBeNull(); // first tick
    expect(refetchFor(3, 10, { version: 3, market: 10 })).toBeNull();
    expect(refetchFor(3, 10, { version: 3, market: 11 })).toBe("market");
    expect(refetchFor(3, 10, { version: 4, market: 11 })).toBe("all");
    expect(refetchFor(3, null, { version: 3 })).toBeNull(); // an older API without the market counter
    for (const key of ["broker", "market", "positions", "deals", "overview"]) expect(isMarketQuery([key])).toBe(true);
    for (const key of ["signals", "agents", "risk", "settings", "signal-paper", "events"]) expect(isMarketQuery([key])).toBe(false);
  });
});

describe("linkSecurityLabel (P-02)", () => {
  it("never claims a verified certificate before a completed request", async () => {
    const { linkSecurityLabel } = await import("../lib/format");
    const tls = (verified: boolean | null, check: "ca_bundle" | "system_trust" = "system_trust") =>
      ({ transport: "https", encryption: "tls", certificate_check: check, certificate_verified: verified });
    expect(linkSecurityLabel(tls(null), "https")).toBe("HTTPS · certificate not verified yet");
    expect(linkSecurityLabel(tls(true), "https")).toBe("HTTPS · certificate verified (system trust store)");
    expect(linkSecurityLabel(tls(true, "ca_bundle"), "https")).toBe("HTTPS · certificate verified (CA bundle)");
    expect(linkSecurityLabel({ encryption: "none", certificate_check: null, certificate_verified: null }, "private_http")).toBe("HTTP · not encrypted");
    expect(linkSecurityLabel({ encryption: "loopback", certificate_check: null, certificate_verified: null }, "loopback")).toBe("Loopback (same machine or tunnel)");
    expect(linkSecurityLabel(undefined, "https")).toBe("HTTPS"); // an older server without the field
    expect(linkSecurityLabel(null, null)).toBeNull();
  });
});
