// Passkeys (WebAuthn, OD-36 A): conversion between the API's JSON (base64url fields) and the browser
// API (ArrayBuffers). The server checks everything (challenge, origin, RP ID, signature, user
// verification); this module only carries bytes. No dependency: the browser API is used directly.

export function toB64url(buffer: ArrayBuffer | Uint8Array): string {
  const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function fromB64url(value: string): ArrayBuffer {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (value.length % 4)) % 4);
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

/** True when this browser has WebAuthn and the page runs on the one origin passkeys are bound to. */
export function passkeysUsableHere(passkeyOrigin: string | null | undefined): boolean {
  if (!passkeyOrigin || typeof window === "undefined") return false;
  return window.location.origin === passkeyOrigin && typeof window.PublicKeyCredential === "function"
    && typeof navigator.credentials?.get === "function";
}

interface CredentialDescriptorJson { type: "public-key"; id: string; transports?: string[] }

export interface CreationOptionsJson {
  challenge: string;
  rp: { id: string; name: string };
  user: { id: string; name: string; displayName: string };
  pubKeyCredParams: Array<{ type: "public-key"; alg: number }>;
  timeout?: number;
  attestation?: AttestationConveyancePreference;
  authenticatorSelection?: AuthenticatorSelectionCriteria;
  excludeCredentials?: CredentialDescriptorJson[];
}

export interface RequestOptionsJson {
  challenge: string;
  rpId: string;
  timeout?: number;
  userVerification?: UserVerificationRequirement;
  allowCredentials?: CredentialDescriptorJson[];
}

export type CredentialJson = {
  id: string;
  rawId: string;
  type: "public-key";
  response: Record<string, string | string[] | null>;
};

const descriptor = (d: CredentialDescriptorJson): PublicKeyCredentialDescriptor => ({
  type: "public-key",
  id: fromB64url(d.id),
  ...(d.transports ? { transports: d.transports as AuthenticatorTransport[] } : {}),
});

export function creationOptions(json: CreationOptionsJson): PublicKeyCredentialCreationOptions {
  // WebAuthn L3 "hints": prefer the device's own authenticator (Apple Passwords / iCloud Keychain, Windows Hello,
  // Google Password Manager) over a QR code or a security key; nothing is forced and older browsers ignore it.
  return {
    ...({ hints: ["client-device"] } as object),
    challenge: fromB64url(json.challenge),
    rp: json.rp,
    user: { ...json.user, id: fromB64url(json.user.id) },
    pubKeyCredParams: json.pubKeyCredParams,
    timeout: json.timeout,
    attestation: json.attestation ?? "none",
    authenticatorSelection: json.authenticatorSelection,
    excludeCredentials: (json.excludeCredentials ?? []).map(descriptor),
  };
}

export function requestOptions(json: RequestOptionsJson): PublicKeyCredentialRequestOptions {
  return {
    challenge: fromB64url(json.challenge),
    rpId: json.rpId,
    timeout: json.timeout,
    userVerification: json.userVerification ?? "required",
    allowCredentials: (json.allowCredentials ?? []).map(descriptor),
  };
}

export function credentialToJson(credential: PublicKeyCredential): CredentialJson {
  const response = credential.response as AuthenticatorAttestationResponse & AuthenticatorAssertionResponse;
  const out: Record<string, string | string[] | null> = { clientDataJSON: toB64url(response.clientDataJSON) };
  if ("attestationObject" in response && response.attestationObject) {
    out.attestationObject = toB64url(response.attestationObject);
    if (typeof response.getTransports === "function") out.transports = response.getTransports();
  }
  if ("authenticatorData" in response && response.authenticatorData) {
    out.authenticatorData = toB64url(response.authenticatorData);
    out.signature = toB64url(response.signature);
    out.userHandle = response.userHandle ? toB64url(response.userHandle) : null;
  }
  return { id: credential.id, rawId: toB64url(credential.rawId), type: "public-key", response: out };
}

// Safari (and other browsers) allow the passkey prompt only as the direct result of a tap: the options are
// therefore converted BEFORE the tap, and these functions call the browser API first, with nothing awaited
// before it. Never put a network request between the click and navigator.credentials.create/get.
export function createPasskeyNow(options: PublicKeyCredentialCreationOptions): Promise<CredentialJson> {
  return navigator.credentials.create({ publicKey: options }).then((credential) => {
    if (!credential) throw new DOMException("The browser returned no passkey.", "NotAllowedError");
    return credentialToJson(credential as PublicKeyCredential);
  });
}

export function getPasskeyNow(options: PublicKeyCredentialRequestOptions): Promise<CredentialJson> {
  return navigator.credentials.get({ publicKey: options, mediation: "optional" }).then((credential) => {
    if (!credential) throw new DOMException("The browser returned no passkey.", "NotAllowedError");
    return credentialToJson(credential as PublicKeyCredential);
  });
}

/** A browser-side WebAuthn failure in plain words (null when it is not one). */
export function browserError(error: unknown): string | null {
  if (!(error instanceof DOMException)) return null;
  switch (error.name) {
    case "NotAllowedError":
      return "The device prompt was cancelled, timed out or not allowed by the browser. Try again.";
    case "AbortError":
      return "The device prompt was cancelled.";
    case "InvalidStateError":
      return "This device already holds a passkey for this account.";
    case "SecurityError":
      return "The browser refused: passkeys work only on the dashboard's own address.";
    case "NotSupportedError":
      return "This device cannot create a supported passkey.";
    default:
      return "The browser could not complete the passkey request.";
  }
}

/** The browser refused or the operator cancelled (no request reached the server). */
export function cancelled(error: unknown): boolean {
  return error instanceof DOMException && (error.name === "NotAllowedError" || error.name === "AbortError");
}
