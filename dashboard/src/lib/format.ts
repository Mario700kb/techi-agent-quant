// Formatting helpers. `null`/`undefined` always render as an em dash: unknown is never zero.

export const DASH = "—";

const PRICE_DIGITS: Record<string, number> = { XAUUSD: 2, XAGUSD: 3, USDJPY: 3, EURJPY: 3, GBPJPY: 3 };

export function priceDigits(instrument: string): number {
  return PRICE_DIGITS[instrument.toUpperCase()] ?? (instrument.toUpperCase().endsWith("JPY") ? 3 : 5);
}

export function formatPrice(value: number | null | undefined, instrument: string): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  const digits = priceDigits(instrument);
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function formatNumber(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function formatMoney(value: number | null | undefined, currency: string | null = "USD"): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  const amount = value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency ? `${amount} ${currency}` : amount;
}

export function formatSigned(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  const text = Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return value > 0 ? `+${text}` : value < 0 ? `−${text}` : text;
}

export function formatPercent(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatLatency(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return DASH;
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return DASH;
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
}

export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return DASH;
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return DASH;
  const seconds = Math.round((now - then) / 1000);
  if (Math.abs(seconds) < 5) return "just now";
  const past = seconds >= 0;
  const text = formatDuration(Math.abs(seconds)).split(" ")[0];
  return past ? `${text} ago` : `in ${text}`;
}

export function formatTimestamp(iso: string | null | undefined, zone: "utc" | "local" = "utc"): string {
  if (!iso) return DASH;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return DASH;
  if (zone === "local") {
    return date.toLocaleString(undefined, { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  return `${date.toISOString().slice(0, 19).replace("T", " ")} UTC`;
}

/** The browser's IANA zone name (e.g. "Europe/Tirane"), or "local" when unavailable. */
export function localZoneName(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "local";
  } catch {
    return "local";
  }
}

/** "UTC+2" / "UTC−3.5" for a trade-server offset in hours. */
export function formatUtcOffset(hours: number | null | undefined): string {
  if (hours === null || hours === undefined || !Number.isFinite(hours)) return DASH;
  if (hours === 0) return "UTC";
  return `UTC${hours > 0 ? "+" : "−"}${Math.abs(hours)}`;
}

export function titleCase(text: string | null | undefined): string {
  if (!text) return DASH;
  return text.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** P-02: an honest label for the gateway link (English key; translate at render). Never claims a verified
 *  certificate before a request has completed with verification on. */
export function linkSecurityLabel(sec: { encryption: string; certificate_check: string | null; certificate_verified: boolean | null } | null | undefined,
  transport: string | null): string | null {
  if (!sec) return transport ? transport.toUpperCase() : null;
  switch (sec.encryption) {
    case "tls":
      if (sec.certificate_verified) return sec.certificate_check === "ca_bundle" ? "HTTPS · certificate verified (CA bundle)" : "HTTPS · certificate verified (system trust store)";
      return "HTTPS · certificate not verified yet";
    case "wireguard": return "Tailscale · encrypted (WireGuard)";
    case "none": return "HTTP · not encrypted";
    case "loopback": return "Loopback (same machine or tunnel)";
    default: return "Unknown transport";
  }
}
