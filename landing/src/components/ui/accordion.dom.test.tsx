// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "./accordion";

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(
    <Accordion type="single" collapsible>
      {["first", "second"].map((name) => (
        <AccordionItem key={name} value={name}>
          <AccordionTrigger>{`Question ${name}`}</AccordionTrigger>
          <AccordionContent>{`Answer ${name}`}</AccordionContent>
        </AccordionItem>
      ))}
    </Accordion>,
  ));
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const press = (name: string) => act(async () =>
  [...host.querySelectorAll("button")].find((button) => button.textContent === `Question ${name}`)!.click());

it("opens one answer at a time and closes it again", async () => {
  expect(host.textContent).not.toContain("Answer");
  await press("first");
  expect(host.textContent).toContain("Answer first");
  await press("second");
  expect(host.textContent).not.toContain("Answer first");
  expect(host.textContent).toContain("Answer second");
  await press("second");
  expect(host.textContent).not.toContain("Answer");
});

it("moves with animations that the site's stylesheet has", async () => {
  await press("first");
  const classes = host.querySelector('[data-slot="accordion-content"]')!.className;
  const moves = [...classes.matchAll(/data-\[state=(?:open|closed)\]:animate-([\w-]+)/g)].map(([, name]) => name);
  expect(moves).toHaveLength(2);

  const from = path.resolve("src/app/globals.css");
  const load = createRequire(createRequire(from).resolve("@tailwindcss/postcss"));
  const sheet = readFileSync(from, "utf8")
    .replace('@import "tailwindcss";', `@import "tailwindcss" source(none);\n@source inline("${classes}");`);
  const { css } = await load("postcss")([load("@tailwindcss/postcss")()]).process(sheet, { from });
  for (const name of moves) {
    expect(css).toMatch(new RegExp(`animation: ${name} `));
    expect(css.match(new RegExp(`@keyframes ${name} \\{[^@]*--radix-accordion-content-height`, "g"))).toHaveLength(1);
  }
});
