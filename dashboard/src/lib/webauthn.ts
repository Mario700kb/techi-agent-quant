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
  return {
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

export async function createPasskey(json: CreationOptionsJson): Promise<CredentialJson> {
  const credential = await navigator.credentials.create({ publicKey: creationOptions(json) });
  if (!credential) throw new Error("no credential");
  return credentialToJson(credential as PublicKeyCredential);
}

export async function getPasskey(json: RequestOptionsJson): Promise<CredentialJson> {
  const credential = await navigator.credentials.get({ publicKey: requestOptions(json), mediation: "optional" });
  if (!credential) throw new Error("no credential");
  return credentialToJson(credential as PublicKeyCredential);
}

/** The browser refused or the operator cancelled (no request reached the server). */
export function cancelled(error: unknown): boolean {
  return error instanceof DOMException && (error.name === "NotAllowedError" || error.name === "AbortError");
}
