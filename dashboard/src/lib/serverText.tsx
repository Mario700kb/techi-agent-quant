// Server-written text in the dashboard's language (v03.4.7; CLAUDE.md "Server message codes").
//
// 1. Coded messages: the API sends `x` (English, unchanged) and `x_msg` = {code, params}. The code is
//    looked up in api/serverMessages.json (generated from maq_api.messages.TEMPLATES); its English
//    template IS the dictionary key ("KEY@<code>" may give a per-code form). Nested messages in the
//    params are rendered in their place. An unknown code falls back to the English text.
// 2. Text without a code (stored event rows, recorded artifacts such as the market-research snapshot,
//    constant notices): exact known sentences and ANCHORED templates of texts this codebase emits
//    (lib/serverTextKnown.json plus the coded templates; the backend test checks each is still emitted).
//    Captured parameters are translated only when they are themselves a known server text.
//    Anything else is shown exactly as the server wrote it: records and artifacts are never changed.
// English always shows the server's text.
import CODES from "../api/serverMessages.json";
import { sqEntries } from "./i18nDictionary";
import { useLanguage, type Language } from "./i18n";
import KNOWN from "./serverTextKnown.json";

export type ServerParam = string | number | ServerMsg;
export interface ServerMsg { code: string; params?: Record<string, ServerParam> }

export const SERVER_TEMPLATES: Readonly<Record<string, string>> = CODES;
export const KNOWN_SERVER_TEXT: readonly string[] = KNOWN;

const PLACEHOLDER = /\{(\w+)\}/g;
const codeContext = (code: string) => `@${code.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;

function fill(template: string, vars: Record<string, string>): string {
  return template.replace(PLACEHOLDER, (whole, key: string) => vars[key] ?? whole);
}

/** The Albanian form of a coded template ("KEY@code" first, then the plain key); undefined: none. */
function albanian(template: string, code?: string): string | undefined {
  const sq = sqEntries();
  return (code ? sq[template + codeContext(code)] : undefined) ?? sq[template];
}

function renderCoded(language: Language, msg: ServerMsg, depth = 0): string | null {
  const template = SERVER_TEMPLATES[msg.code];
  if (template === undefined || depth > 4) return null;
  const vars: Record<string, string> = {};
  for (const [key, value] of Object.entries(msg.params ?? {})) {
    if (typeof value === "object" && value !== null) {
      const nested = renderCoded(language, value, depth + 1);
      if (nested === null) return null; // an unknown nested code: show the server's English text
      vars[key] = nested;
    } else vars[key] = String(value);
  }
  const target = language === "sq" ? albanian(template, msg.code) ?? template : template;
  return fill(target, vars);
}

interface Pattern { template: string; code?: string; names: string[]; re: RegExp; weight: number }
let compiled: { exact: Map<string, { template: string; code?: string }>; patterns: Pattern[] } | null = null;

function index() {
  if (compiled) return compiled;
  const exact = new Map<string, { template: string; code?: string }>();
  const patterns: Pattern[] = [];
  const add = (template: string, code?: string) => {
    const names = [...template.matchAll(PLACEHOLDER)].map((m) => m[1] ?? "");
    if (names.length === 0) {
      if (!exact.has(template)) exact.set(template, { template, code });
      return;
    }
    const source = template.split(PLACEHOLDER).map((part, i) => (i % 2 === 0 ? part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") : "([\\s\\S]*?)")).join("");
    const weight = template.replace(PLACEHOLDER, "").length;
    patterns.push({ template, code, names, re: new RegExp(`^${source}$`), weight });
  };
  for (const [code, template] of Object.entries(SERVER_TEMPLATES)) add(template, code);
  for (const template of KNOWN_SERVER_TEXT) add(template);
  patterns.sort((a, b) => b.weight - a.weight || a.template.localeCompare(b.template)); // most specific first
  compiled = { exact, patterns };
  return compiled;
}

/** A text this codebase emits, in Albanian; null when it is not a known server text. */
function known(text: string, depth: number): string | null {
  const { exact, patterns } = index();
  const hit = exact.get(text);
  if (hit) return albanian(hit.template, hit.code) ?? null;
  if (depth > 2) return null;
  for (const p of patterns) {
    const m = p.re.exec(text);
    if (!m) continue;
    const target = albanian(p.template, p.code);
    if (target === undefined) return null;
    const vars: Record<string, string> = {};
    p.names.forEach((name, i) => {
      const value = m[i + 1] ?? "";
      vars[name] = known(value, depth + 1) ?? value;
    });
    return fill(target, vars);
  }
  return null;
}

/** The server's text in `language`: a coded message when its code is known, else a known sentence
 *  or template, else exactly the server's text. */
export function localizeServer(language: Language, text: string | null | undefined, msg?: ServerMsg | null): string {
  if (text === null || text === undefined) return "";
  if (language !== "sq") return text;
  if (msg) {
    const coded = renderCoded(language, msg);
    if (coded !== null) return coded;
  }
  return known(text, 0) ?? sqEntries()[text] ?? text;
}

export function useServerText(): (text: string | null | undefined, msg?: ServerMsg | null) => string {
  const language = useLanguage();
  return (text, msg) => localizeServer(language, text, msg);
}

/** Renders a server text in the chosen language (see `localizeServer`). */
export function ServerText({ text, msg }: { text: string | null | undefined; msg?: ServerMsg | null }) {
  const st = useServerText();
  return <>{st(text, msg)}</>;
}
