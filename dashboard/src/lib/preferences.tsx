import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, type ReactNode } from "react";
import { api } from "../api/client";
import type { Preferences } from "../api/types";
import { DictionaryGate } from "./i18n";
import { rememberLanguage, rememberedLanguage } from "./i18nDictionary";

export const DEFAULT_PREFERENCES: Preferences = {
  theme: "dark",
  price_colors: "green_up",
  refresh_seconds: 15,
  instruments: [],
  timezone: "utc",
  language: "en",
};

const PreferencesContext = createContext<Preferences>(DEFAULT_PREFERENCES);

export function PreferencesProvider({ children }: { children: ReactNode }) {
  const { data } = useQuery({ queryKey: ["settings"], queryFn: api.settings, staleTime: 60_000 });
  // P2-04: until the settings answer, the language last used on this device (never a server value of its own)
  const preferences = data?.preferences ?? { ...DEFAULT_PREFERENCES, language: rememberedLanguage() ?? DEFAULT_PREFERENCES.language };
  const language = preferences.language === "sq" ? "sq" : "en";
  useEffect(() => {
    document.documentElement.classList.toggle("dark", preferences.theme === "dark");
  }, [preferences.theme]);
  useEffect(() => {
    document.documentElement.lang = language;
    if (data) rememberLanguage(language);
  }, [language, data]);
  return (
    <PreferencesContext.Provider value={preferences}>
      <DictionaryGate language={language}>{children}</DictionaryGate>
    </PreferencesContext.Provider>
  );
}

/** The sign-in screens run before the preferences can be read: they choose the language locally. */
export function LanguageScope({ language, children }: { language: "en" | "sq"; children: ReactNode }) {
  return (
    <PreferencesContext.Provider value={{ ...DEFAULT_PREFERENCES, language }}>
      <DictionaryGate language={language}>{children}</DictionaryGate>
    </PreferencesContext.Provider>
  );
}

export function usePreferences(): Preferences {
  return useContext(PreferencesContext);
}

/** Text colour classes for BUY / SELL under the chosen convention. */
export function actionTone(action: string | null | undefined, scheme: Preferences["price_colors"]): string {
  if (action === "HOLD" || !action) return "text-ink-2";
  const up = action === "BUY";
  if (scheme === "colorblind") return up ? "text-sky-500 dark:text-sky-400" : "text-orange-500 dark:text-orange-400";
  const green = "text-emerald-600 dark:text-emerald-400";
  const red = "text-rose-600 dark:text-rose-400";
  if (scheme === "red_up") return up ? red : green;
  return up ? green : red;
}
