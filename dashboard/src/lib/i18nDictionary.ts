// P2-04: the Albanian dictionary (lib/i18n-sq.ts, ~4 400 entries) is its own chunk, fetched only when the language is
// Albanian. English needs no dictionary (the English text is the key). Until the chunk has loaded, the providers in
// lib/preferences.tsx show a loader instead of English text (DictionaryGate in lib/i18n.tsx), so an Albanian operator
// never sees untranslated keys. The last language is remembered on this device so the chunk is requested at start-up,
// in parallel with the settings read.
export type Dictionary = Readonly<Record<string, string>>;

const EMPTY: Dictionary = Object.freeze({});
const HINT_KEY = "techi.language";

let sq: Dictionary | null = null;
let pending: Promise<Dictionary> | null = null;
const listeners = new Set<() => void>();

/** The loaded Albanian dictionary, or null while it is not loaded. */
export function sqDictionary(): Dictionary | null {
  return sq;
}

/** The Albanian dictionary for a lookup: empty (English fallback) while it is not loaded. */
export function sqEntries(): Dictionary {
  return sq ?? EMPTY;
}

/** Load the Albanian dictionary once; concurrent callers share the request. A failed load can be retried. */
export function loadSq(): Promise<Dictionary> {
  if (sq) return Promise.resolve(sq);
  pending ??= import("./i18n-sq").then(
    (module) => {
      sq = module.SQ;
      for (const listener of listeners) listener();
      return module.SQ;
    },
    (error: unknown) => {
      pending = null;
      throw error;
    },
  );
  return pending;
}

export function subscribeSq(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The language last used on this device (a hint for the start-up only; the server's preference decides). */
export function rememberedLanguage(): "en" | "sq" | null {
  try {
    const value = window.localStorage.getItem(HINT_KEY);
    return value === "sq" || value === "en" ? value : null;
  } catch {
    return null;
  }
}

export function rememberLanguage(language: "en" | "sq"): void {
  try {
    window.localStorage.setItem(HINT_KEY, language);
  } catch {
    /* a convenience only */
  }
}

/** Start the Albanian chunk early when this device last used Albanian. */
export function preloadRememberedLanguage(): void {
  if (rememberedLanguage() === "sq") void loadSq().catch(() => undefined);
}

/** Tests only: forget the loaded dictionary (to exercise the loading path). */
export function resetSqForTests(): void {
  sq = null;
  pending = null;
}
