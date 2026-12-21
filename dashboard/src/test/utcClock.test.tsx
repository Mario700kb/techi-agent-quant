import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";
import { UtcClock } from "../components/Layout";
import { LanguageScope } from "../lib/preferences";
import { loadSq } from "../lib/i18nDictionary";

// P2-04: the Albanian dictionary is loaded on demand; these tests call the translation functions directly.
beforeAll(async () => { await loadSq(); });

describe("UtcClock", () => {
  it("shows the UTC time and date whatever the browser's zone", () => {
    render(<UtcClock now={new Date("2026-11-19T23:31:14Z")} />);
    const clock = screen.getByTestId("utc-clock");
    expect(clock).toHaveTextContent("23:31:14");
    expect(clock).toHaveTextContent("UTC");
    expect(clock.getAttribute("title")).toContain("Thu 19 Nov");
    expect(clock.getAttribute("title")).toContain("reset at 00:00 UTC");
  });

  it("shows the weekday and month in Albanian and the local time without AM/PM", () => {
    render(<LanguageScope language="sq"><UtcClock now={new Date("2026-11-26T02:44:00Z")} /></LanguageScope>);
    const clock = screen.getByTestId("utc-clock");
    expect(clock).toHaveTextContent("02:44:00");
    expect(clock.getAttribute("title")).toMatch(/enj/);
    expect(clock.getAttribute("title")).toMatch(/nën/);
    expect(clock.getAttribute("title")).not.toMatch(/Thu|Nov/);
    expect(clock.getAttribute("title")).not.toMatch(/\b(AM|PM)\b/);
  });
});
