import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeAll } from "vitest";

// P2-04: the pages (React.lazy) and the Albanian dictionary are separate chunks. Evaluate their modules once before
// the tests, as the static imports did before code splitting, so a test's waiting time is not spent transforming
// source files. The lazy routes and the dictionary gate still resolve through their own code paths: this only warms
// the module cache (the dictionary store stays empty until lib/i18nDictionary.loadSq runs).
beforeAll(async () => {
  await Promise.all(Object.values(import.meta.glob("../pages/*.tsx")).map((load) => load()));
  await import("../lib/i18n-sq");
}, 60_000);

afterEach(() => cleanup());
