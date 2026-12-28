import { configure } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach } from "vitest";

// P2-04: the pages (React.lazy) and the Albanian dictionary are separate chunks. Evaluate their modules once before
// the tests, as the static imports did before code splitting, so a test's waiting time is not spent transforming
// source files. The lazy routes and the dictionary gate still resolve through their own code paths: this only warms
// the module cache (the dictionary store stays empty until lib/i18nDictionary.loadSq runs).
beforeAll(async () => {
  await Promise.all(Object.values(import.meta.glob("../pages/*.tsx")).map((load) => load()));
  await import("../lib/i18n-sq");
}, 60_000);

afterEach(() => { cleanup(); window.sessionStorage.clear(); });

// The folds of a page (kit.TechDetails, ``lazy``) build and read their content once they are opened. A test looks for that content, so every lazy
// fold is opened here as an operator would; a test about what a page reads by itself keeps them closed.
new MutationObserver(() => {
  if ((globalThis as { keepFolds?: boolean }).keepFolds) return;
  document.querySelectorAll<HTMLDetailsElement>('details[data-fold="lazy"]:not([open])').forEach((fold) => { fold.open = true; });
}).observe(document, { childList: true, subtree: true });

// pages load lazily: on a busy machine the first render of one can take longer than the default second
configure({ asyncUtilTimeout: 4000 });

// the learning record is read only when the operator asks for it (lib/learning.tsx); most tests are about what it shows, so it counts as asked for
beforeEach(async () => {
  if (!(globalThis as { keepFolds?: boolean }).keepFolds) (await import("../lib/learning")).askForLearning(true);
});
