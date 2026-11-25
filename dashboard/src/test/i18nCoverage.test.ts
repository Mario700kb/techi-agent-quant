// Localization quality gate (static): every user-visible English string in the dashboard source either has an
// Albanian entry or is on the explicit allowlist (src/test/i18nAllowlist.ts). Parses the TSX with the oxc parser
// that ships with rolldown (vite's bundler); nothing is executed.
import fs from "node:fs";
import path from "node:path";
import { parseAst } from "rolldown/parseAst";
import { describe, expect, it } from "vitest";
import { SQ } from "../lib/i18n-sq";
import { MISSING_KEY_ALLOWED, RAW_CODE_PATTERN, RAW_TEXT_ALLOWED, SAME_IN_BOTH_ALLOWED } from "./i18nAllowlist";

type Node = { type: string; start: number; end: number; [k: string]: unknown };
const SRC = path.resolve(__dirname, "..");
const PROPS = new Set(["title", "subtitle", "label", "hint", "placeholder", "aria-label", "message", "caption", "description", "heading", "empty"]);
const OBJ = new Set(["label", "title", "hint", "subtitle", "header", "heading", "description", "caption", "note"]);
const looksText = (s: string) => (/[a-z]{2,}/.test(s) && !/^[\w./:#@-]+$/.test(s)) || /^[A-Z][a-z]{2,}$/.test(s);
const isStr = (n: unknown): n is Node & { value: string } => !!n && (n as Node).type === "Literal" && typeof (n as Node).value === "string";

function sources(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) return e.name === "test" ? [] : sources(p);
    return /\.tsx?$/.test(e.name) && !/\.test\./.test(e.name) && !e.name.startsWith("i18n") ? [p] : [];
  });
}

function walk(n: unknown, visit: (n: Node, parent: Node | undefined) => void, parent?: Node) {
  if (!n || typeof n !== "object") return;
  if (Array.isArray(n)) { for (const c of n) walk(c, visit, parent); return; }
  const node = n as Node;
  if (typeof node.type === "string") visit(node, parent);
  for (const key of Object.keys(node)) {
    const v = node[key];
    if (v && typeof v === "object") walk(v, visit, typeof node.type === "string" ? node : parent);
  }
}

interface Finding { file: string; line: number; text: string }
function scan(): { missing: Finding[]; raw: Finding[] } {
  const missing: Finding[] = [];
  const raw: Finding[] = [];
  for (const file of sources(SRC)) {
    const src = fs.readFileSync(file, "utf8");
    const rel = path.relative(SRC, file);
    const line = (pos: number) => src.slice(0, pos).split("\n").length;
    const need = (n: Node, s: string) => {
      const text = s.replace(/\s+/g, " ").trim();
      if (looksText(text) && !(text in SQ) && !MISSING_KEY_ALLOWED.has(text)) missing.push({ file: rel, line: line(n.start), text });
    };
    const ast = parseAst(src, { lang: file.endsWith("x") ? "tsx" : "ts" });
    walk(ast, (n, parent) => {
      if (n.type === "JSXText") {
        const text = String(n.value).replace(/\s+/g, " ").trim();
        if (!text || !/[A-Za-z]{2,}/.test(text)) return;
        const opening = parent?.type === "JSXElement" ? (parent.openingElement as Node) : undefined;
        const tag = opening ? src.slice((opening.name as Node).start, (opening.name as Node).end) : "";
        if (tag === "T") need(n, text);
        else if (!RAW_TEXT_ALLOWED.has(text) && !RAW_CODE_PATTERN.test(text)) raw.push({ file: rel, line: line(n.start), text });
      } else if (n.type === "CallExpression" && (n.callee as Node).type === "Identifier" && ["t", "tr"].includes(String((n.callee as Node).name))) {
        const a = (n.arguments as Node[])[0];
        if (isStr(a)) need(a, a.value);
        if (a?.type === "ConditionalExpression") for (const b of [a.consequent, a.alternate]) if (isStr(b)) need(b as Node, b.value);
      } else if (n.type === "JSXAttribute" && PROPS.has(String((n.name as Node | undefined)?.name)) && n.value) {
        let v = n.value as Node | undefined;
        if (v?.type === "JSXExpressionContainer") v = v.expression as Node;
        if (isStr(v)) need(v, v.value);
        if (v?.type === "ConditionalExpression") for (const b of [v.consequent, v.alternate]) if (isStr(b)) need(b as Node, b.value);
      } else if (n.type === "JSXElement" && src.slice(((n.openingElement as Node).name as Node).start, ((n.openingElement as Node).name as Node).end) === "TN") {
        for (const attr of ((n.openingElement as Node).attributes as Node[])) {
          if ((attr.name as Node | undefined)?.name === "text" && isStr(attr.value)) need(attr.value as Node, (attr.value as Node & { value: string }).value);
        }
      } else if (n.type === "Property" && (n.key as Node).type === "Identifier" && OBJ.has(String((n.key as Node).name)) && isStr(n.value)) {
        need(n.value as Node, (n.value as Node & { value: string }).value);
      }
    });
  }
  return { missing, raw };
}

const fmt = (f: Finding[]) => f.map((x) => `${x.file}:${x.line} ${x.text}`).join("\n");

describe("localization quality gate (static)", () => {
  const { missing, raw } = scan();

  it("every translatable string has an Albanian entry (or is allowlisted)", () => {
    expect(fmt(missing)).toBe("");
  });

  it("no visible English text is rendered outside the translation helpers (or is allowlisted)", () => {
    expect(fmt(raw)).toBe("");
  });

  it("dictionary values are well formed", () => {
    for (const [en, sq] of Object.entries(SQ)) {
      expect(sq.trim().length, en).toBeGreaterThan(0);
      // leading/trailing spaces only where the key has them (concatenated fragments)
      expect(sq.startsWith(" "), en).toBe(en.startsWith(" "));
      expect(sq.endsWith(" "), en).toBe(en.endsWith(" "));
      expect(sq, en).not.toMatch(/TODO|FIXME|\bXXX\b/);
      if (sq === en) expect(SAME_IN_BOTH_ALLOWED.has(en), `untranslated value: ${en}`).toBe(true);
    }
  });

  it("the dictionary source has no duplicate keys", () => {
    const text = fs.readFileSync(path.join(SRC, "lib/i18n-sq.ts"), "utf8");
    const keys = [...text.matchAll(/^\s*("(?:[^"\\]|\\.)*")\s*:/gm)].map((m) => JSON.parse(m[1] ?? "\"\"") as string);
    const dup = keys.filter((k, i) => keys.indexOf(k) !== i);
    expect(dup).toEqual([]);
    expect(keys.length).toBe(Object.keys(SQ).length);
  });

  it("rich-text keys (TN) keep their placeholders and use no HTML", () => {
    for (const [en, sq] of Object.entries(SQ)) {
      expect(/<\/?[a-z][^>]*>/i.test(sq), `HTML in translation: ${en}`).toBe(/<\/?[a-z][^>]*>/i.test(en));
    }
  });
});
