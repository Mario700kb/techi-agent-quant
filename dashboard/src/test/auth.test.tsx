// Operator sign-in in the dashboard (Phase 3.2a / M5; ADR-0015 §1-3).
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json, mockApi, renderApp, scenarios, SIGNED_IN_SESSION, type FetchCall } from "./render";

afterEach(() => vi.unstubAllGlobals());

interface AuthScript {
  stage: "none" | "enrolment" | "full";
  configured?: boolean;
  storeAvailable?: boolean;
  failData?: boolean;
}

/** A stateful auth backend in front of the scenario mock for data routes. */
function authBackend(script: AuthScript) {
  const { fetchMock } = mockApi(scenarios.loaded);
  const calls: FetchCall[] = [];
  let stage = script.stage;
  const stub = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const headers = { ...((init?.headers as Record<string, string> | undefined) ?? {}) };
    calls.push({ method, url: url.pathname, body, headers });
    const path = url.pathname.replace(/^\/api\/v1\//, "");
    if (path === "auth/status") return json({ auth_configured: script.configured ?? true, stage });
    if (path === "auth/session") {
      return json({ ...SIGNED_IN_SESSION, stage, csrf_token: `csrf-${stage}`,
        credential_store: { available: script.storeAvailable ?? true, reason: script.storeAvailable === false ? "missing" : null } });
    }
    if (path === "auth/login") {
      if (body.password !== "right-password-123") return json({ error: "invalid_credentials" }, 401);
      if (stage === "enrolment") return json({ stage: "enrolment", csrf_token: "csrf-enrolment" });
      return json({ stage: "totp", pre_auth_token: "pre-auth-1", expires_in: 300 });
    }
    if (path === "auth/totp") {
      const ok = body.code === "123456" || body.recovery_code === "ABCDE-FGHIJ";
      if (!ok) return json({ error: "invalid_code" }, 401);
      stage = "full";
      return json({ stage: "full", csrf_token: "csrf-full", operator: SIGNED_IN_SESSION.operator, recovery_codes_remaining: 9 });
    }
    if (path === "auth/totp/enrol") return json({ otpauth_uri: "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP", secret: "JBSWY3DPEHPK3PXP" });
    if (path === "auth/totp/enrol/confirm") {
      if (body.code !== "654321") return json({ error: "invalid_code" }, 401);
      stage = "full";
      return json({ stage: "full", csrf_token: "csrf-full", operator: SIGNED_IN_SESSION.operator,
        recovery_codes: Array.from({ length: 10 }, (_, i) => `CODE${i}-AAAAA`) });
    }
    if (path === "auth/logout") {
      stage = "none";
      return json({ stage: "none" });
    }
    if (stage !== "full" || script.failData) return json({ error: "authentication_required" }, 401);
    return fetchMock(input, init);
  });
  vi.stubGlobal("fetch", stub);
  return { calls };
}

const dataCalls = (calls: FetchCall[]) => calls.filter((c) => !c.url.startsWith("/api/v1/auth/"));

describe("sign-in", () => {
  it("shows the sign-in form and loads no data until signed in", async () => {
    const { calls } = authBackend({ stage: "none" });
    renderApp("/");
    expect(await screen.findByRole("form", { name: "Sign in" })).toBeInTheDocument();
    expect(dataCalls(calls)).toEqual([]);
  });

  it("password, then authenticator code, then the dashboard", async () => {
    const { calls } = authBackend({ stage: "none" });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText("Username"), "operator");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign-in failed");
    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "right-password-123");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await userEvent.type(await screen.findByLabelText("Authenticator code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findAllByText("TRADING EXECUTION: DISABLED")).length).toBeGreaterThan(0);
    const totp = calls.find((c) => c.url === "/api/v1/auth/totp")!;
    expect(totp.body).toEqual({ pre_auth_token: "pre-auth-1", code: "123456" });
  });

  it("accepts a recovery code instead", async () => {
    authBackend({ stage: "none" });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText("Username"), "operator");
    await userEvent.type(screen.getByLabelText("Password"), "right-password-123");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await userEvent.click(await screen.findByRole("button", { name: "Use a recovery code instead" }));
    await userEvent.type(screen.getByLabelText("Recovery code"), "ABCDE-FGHIJ");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findAllByText("TRADING EXECUTION: DISABLED")).length).toBeGreaterThan(0);
  });

  it("explains a missing operator account", async () => {
    authBackend({ stage: "none", configured: false });
    renderApp("/");
    expect(await screen.findByText("No operator account exists yet.")).toBeInTheDocument();
  });
});

describe("enrolment", () => {
  it("shows the secret once, confirms a code and shows recovery codes once", async () => {
    authBackend({ stage: "enrolment" });
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "Set up an authenticator" }));
    expect(await screen.findByLabelText("Authenticator secret")).toHaveTextContent("JBSWY3DPEHPK3PXP");
    await userEvent.type(screen.getByLabelText("Code from the app"), "654321");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Recovery codes (shown once)")).toBeInTheDocument();
    expect(screen.queryByLabelText("Authenticator secret")).toBeNull(); // not shown again
    const go = screen.getByRole("button", { name: "Continue to the dashboard" });
    expect(go).toBeDisabled();
    await userEvent.click(screen.getByLabelText("I have stored these codes"));
    await userEvent.click(go);
    expect((await screen.findAllByText("TRADING EXECUTION: DISABLED")).length).toBeGreaterThan(0);
  });
});

describe("session", () => {
  it("sends the CSRF token on writes and keeps it out of web storage", async () => {
    const { calls } = authBackend({ stage: "full" });
    renderApp("/settings");
    await screen.findAllByText("TRADING EXECUTION: DISABLED");
    await waitFor(() => expect(screen.queryAllByText(/Loading…/).length).toBe(0), { timeout: 3000 });
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    const logout = calls.find((c) => c.url === "/api/v1/auth/logout")!;
    expect(logout.headers["X-CSRF-Token"]).toBe("csrf-full");
    expect(JSON.stringify({ ...localStorage })).not.toContain("csrf");
    expect(JSON.stringify({ ...sessionStorage })).not.toContain("csrf");
    expect(await screen.findByRole("form", { name: "Sign in" })).toBeInTheDocument();
  });

  it("returns to sign-in when the API answers 401", async () => {
    authBackend({ stage: "full", failData: true });
    renderApp("/");
    expect(await screen.findByText("Your session ended. Sign in again.")).toBeInTheDocument();
  });

  it("warns loudly when the credential store is unavailable", async () => {
    authBackend({ stage: "full", storeAvailable: false });
    renderApp("/");
    expect(await screen.findByText(/CRITICAL: the credential store is unavailable/)).toBeInTheDocument();
  });
});
