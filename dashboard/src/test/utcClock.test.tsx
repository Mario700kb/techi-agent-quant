import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { UtcClock } from "../components/Layout";

describe("UtcClock", () => {
  it("shows the UTC time and date whatever the browser's zone", () => {
    render(<UtcClock now={new Date("2026-11-19T23:31:14Z")} />);
    const clock = screen.getByTestId("utc-clock");
    expect(clock).toHaveTextContent("23:31:14");
    expect(clock).toHaveTextContent("UTC");
    expect(clock).toHaveTextContent("Thu 19 Nov");
    expect(clock.getAttribute("title")).toContain("reset at 00:00 UTC");
  });
});
