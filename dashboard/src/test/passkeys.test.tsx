// OD-36 A: passkey sign-in and Settings → Security (browser WebAuthn API mocked; the server is mocked).
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { creationOptions, credentialToJson, fromB64url, requestOptions, toB64url } from "../lib/webauthn";
import { json, mockApi, renderApp, scenarios, SIGNED_IN_SESSION, type FetchCall } from "./render";

afterEach(() => vi.unstubAllGlobals());

const bytes = (...values: number[]) => new Uint8Array(values).buffer;

function fakeAssertion() {
  return {
    id: "Y3JlZA", rawId: bytes(99, 114, 101, 100), type: "public-key",
    response: { clientDataJSON: bytes(1, 2), authenticatorData: bytes(3), signature: bytes(4, 5), userHandle: bytes(6) },
  };
}

function fakeAttestation() {
  return {
    id: "bmV3", rawId: bytes(110, 101, 119), type: "public-key",
    response: { clientDataJSON: bytes(7), attestationObject: bytes(8, 9), getTransports: () => ["internal", "hybrid"] },
  };
}

function stubWebAuthn() {
  const get = vi.fn(async () => fakeAssertion());
  const create = vi.fn(async () => fakeAttestation());
  vi.stubGlobal("PublicKeyCredential", function PublicKeyCredential() {});
  Object.defineProperty(navigator, "credentials", { configurable: true, value: { get, create } });
  return { get, create };
}

const PASSKEY = { id: "pk-1", label: "iPhone", created_at: "2026-11-30T19:00:00+00:00", last_used_at: null,
  synced: true, backup_eligible: true, transports: ["internal"] };

function backend(options: { stage: "none" | "full"; origin?: string | null; passkeys?: typeof PASSKEY[] }) {
  const { fetchMock } = mockApi(scenarios.loaded);
  const calls: FetchCall[] = [];
  let stage = options.stage;
  let list = [...(options.passkeys ?? [])];
  const origin = options.origin === undefined ? window.location.origin : options.origin;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url: url.pathname, body, headers: { ...((init?.headers as Record<string, string>) ?? {}) } });
    const path = url.pathname.replace(/^\/api\/v1\//, "");
    if (path === "auth/status") return json({ auth_configured: true, stage, passkey_origin: origin });
    if (path === "auth/session") return json({ ...SIGNED_IN_SESSION, stage, csrf_token: "csrf-full" });
    if (path === "auth/passkey/options") return json({ publicKey: { challenge: "AAEC", rpId: "quant.techi.com.al", userVerification: "required", allowCredentials: [] } });
    if (path === "auth/passkey/verify") {
      stage = "full";
      return json({ stage: "full", csrf_token: "csrf-full", operator: SIGNED_IN_SESSION.operator });
    }
    if (path === "auth/passkeys") return json({ passkeys: list, limit: 5, rp_id: "quant.techi.com.al", origin });
    if (path === "auth/passkeys/register/options") {
      if (body.code !== "123456") return json({ error: "invalid_credentials" }, 401);
      return json({ handle: "h-1", publicKey: { challenge: "AAEC", rp: { id: "quant.techi.com.al", name: "TECHI" },
        user: { id: "b3A", name: "operator", displayName: "operator" }, pubKeyCredParams: [{ type: "public-key", alg: -7 }],
        excludeCredentials: [{ type: "public-key", id: "Y3JlZA" }] } });
    }
    if (path === "auth/passkeys/register") {
      const created = { ...PASSKEY, id: "pk-2", label: body.label };
      list = [...list, created];
      return json(created, 201);
    }
    if (/^auth\/passkeys\/[^/]+\/revoke$/.test(path)) {
      list = list.filter((p) => !path.includes(p.id));
      return json({ revoked: "pk-1" });
    }
    if (stage !== "full") return json({ error: "authentication_required" }, 401);
    return fetchMock(input, init);
  }));
  return { calls };
}

describe("webauthn conversion", () => {
  it("round-trips base64url and builds browser options", () => {
    expect(toB64url(fromB64url("AAEC_-8"))).toBe("AAEC_-8");
    const create = creationOptions({ challenge: "AAEC", rp: { id: "x", name: "X" }, user: { id: "b3A", name: "o", displayName: "o" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }], excludeCredentials: [{ type: "public-key", id: "Y3JlZA", transports: ["internal"] }] });
    expect(new Uint8Array(create.challenge as ArrayBuffer)).toEqual(new Uint8Array([0, 1, 2]));
    expect(create.attestation).toBe("none");
    expect(create.excludeCredentials?.[0]?.transports).toEqual(["internal"]);
    expect(requestOptions({ challenge: "AAEC", rpId: "x" }).userVerification).toBe("required");
  });

  it("serializes assertions and attestations", () => {
    const assertion = credentialToJson(fakeAssertion() as unknown as PublicKeyCredential);
    expect(assertion.response).toEqual({ clientDataJSON: "AQI", authenticatorData: "Aw", signature: "BAU", userHandle: "Bg" });
    const attestation = credentialToJson(fakeAttestation() as unknown as PublicKeyCredential);
    expect(attestation.response).toEqual({ clientDataJSON: "Bw", attestationObject: "CAk", transports: ["internal", "hybrid"] });
    expect(attestation.rawId).toBe("bmV3");
  });
});

describe("passkey sign-in", () => {
  it("signs in with one passkey on the passkey origin; the tap opens the prompt with no request before it", async () => {
    const { get } = stubWebAuthn();
    const { calls } = backend({ stage: "none" });
    let callsAtPrompt = -1;
    get.mockImplementationOnce(async () => { callsAtPrompt = calls.length; return fakeAssertion(); });
    renderApp("/");
    const button = await screen.findByRole("button", { name: "Sign in with a passkey" });
    await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/auth/passkey/options")).toBe(true)); // prepared before the tap
    const before = calls.length;
    await userEvent.click(button);
    expect((await screen.findAllByText("TRADING EXECUTION: DISABLED")).length).toBeGreaterThan(0);
    expect(get).toHaveBeenCalledOnce();
    expect(callsAtPrompt).toBe(before); // no network request between the tap and the prompt
    const verify = calls.find((c) => c.url === "/api/v1/auth/passkey/verify")!;
    expect((verify.body as { credential: { response: { userHandle: string } } }).credential.response.userHandle).toBe("Bg");
    expect(calls.some((c) => c.url === "/api/v1/auth/login")).toBe(false);
  });

  it("offers no passkey on another address and keeps the password form", async () => {
    stubWebAuthn();
    backend({ stage: "none", origin: "https://quant.techi.com.al" });
    renderApp("/");
    expect(await screen.findByLabelText("Password")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign in with a passkey" })).toBeNull();
  });

  it("stays on the form quietly when the operator cancels", async () => {
    const { get } = stubWebAuthn();
    get.mockRejectedValueOnce(new DOMException("cancelled", "NotAllowedError"));
    const { calls } = backend({ stage: "none" });
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign in with a passkey" }));
    expect(await screen.findByLabelText("Password")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(calls.some((c) => c.url === "/api/v1/auth/passkey/verify")).toBe(false);
  });
});

describe("Settings → Security", () => {
  it("lists, adds with a fresh password + code, and removes passkeys", async () => {
    const { create } = stubWebAuthn();
    const { calls } = backend({ stage: "full", passkeys: [PASSKEY] });
    renderApp("/settings/security");
    const list = await screen.findByRole("list", { name: "Registered passkeys" });
    expect(within(list).getByText("iPhone")).toBeInTheDocument();
    expect(within(list).getByText("Synced")).toBeInTheDocument();
    expect(within(list).getByText(/last used never/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText(/Name \(for example/), "MacBook");
    await userEvent.click(screen.getByRole("button", { name: "Add a passkey" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Password"), "pw");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "000000");
    await userEvent.click(within(dialog).getByRole("button", { name: "Continue" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Password or code not accepted");
    expect(create).not.toHaveBeenCalled();
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Continue" }));
    // step 2: the options are ready; the separate tap opens the device prompt with no request before it
    const createButton = await within(dialog).findByRole("button", { name: "Create passkey" });
    expect(create).not.toHaveBeenCalled();
    let callsAtPrompt = -1;
    create.mockImplementationOnce(async () => { callsAtPrompt = calls.length; return fakeAttestation(); });
    const before = calls.length;
    await userEvent.click(createButton);
    expect(await screen.findByText("Passkey added.")).toBeInTheDocument();
    expect(callsAtPrompt).toBe(before);
    const registered = calls.find((c) => c.url === "/api/v1/auth/passkeys/register")!;
    expect(registered.body).toMatchObject({ handle: "h-1", label: "MacBook", credential: { rawId: "bmV3" } });
    expect(registered.headers["X-CSRF-Token"]).toBe("csrf-full");

    await userEvent.click((await screen.findAllByRole("button", { name: "Remove" }))[0]!);
    const remove = await screen.findByRole("dialog");
    await userEvent.type(within(remove).getByLabelText("Password"), "pw");
    await userEvent.type(within(remove).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(remove).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("Passkey removed.")).toBeInTheDocument();
    const revoke = calls.find((c) => c.url.endsWith("/revoke"))!;
    expect(revoke.body).toEqual({ password: "pw", code: "123456" });
  });

  it("shows the browser's reason when the device refuses, and adds nothing", async () => {
    const { create } = stubWebAuthn();
    create.mockRejectedValueOnce(new DOMException("exists", "InvalidStateError"));
    const { calls } = backend({ stage: "full", passkeys: [] });
    renderApp("/settings/security");
    await userEvent.click(await screen.findByRole("button", { name: "Add a passkey" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Password"), "pw");
    await userEvent.type(within(dialog).getByLabelText("Authenticator code"), "123456");
    await userEvent.click(within(dialog).getByRole("button", { name: "Continue" }));
    await userEvent.click(await within(dialog).findByRole("button", { name: "Create passkey" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("This device already holds a passkey for this account. (InvalidStateError)");
    expect(calls.some((c) => c.url === "/api/v1/auth/passkeys/register")).toBe(false);
    expect(screen.queryByText("Passkey added.")).toBeNull();
  });

  it("explains where passkeys work when the page is on another address", async () => {
    stubWebAuthn();
    backend({ stage: "full", origin: "https://quant.techi.com.al" });
    renderApp("/settings/security");
    expect(await screen.findByText("Open the dashboard on its domain to use passkeys")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add a passkey" })).toBeDisabled();
  });
});
