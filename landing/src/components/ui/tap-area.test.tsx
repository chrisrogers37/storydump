// @vitest-environment jsdom
import { act, type ReactElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CopyButton } from "@/components/setup/copy-button";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "./dialog";
import { Sheet, SheetContent, SheetDescription, SheetTitle, SheetTrigger } from "./sheet";
import { Switch } from "./switch";

/**
 * The controls that stay smaller than a finger: a switch, the icon that copies a
 * link or a token, and the X that closes a dialog or a drawer. `tap-area` puts
 * 44px to tap around each. There is no layout here, so this reads the class, and
 * that the control is positioned: the area is centred on the nearest positioned
 * box, which must be its own.
 */
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const close = () => [...document.querySelectorAll("button")].find((button) => button.textContent === "Close")!;

const CONTROLS: [string, ReactElement, () => Element][] = [
  ["a switch", <Switch key="switch" aria-label="Example" />, () => document.querySelector('[role="switch"]')!],
  ["the icon that copies", <CopyButton key="copy" value="Example" />, () => document.querySelector("button")!],
  [
    "the X of a dialog",
    <Dialog key="dialog" defaultOpen>
      <DialogTrigger>Edit</DialogTrigger>
      <DialogContent><DialogTitle>Example</DialogTitle><DialogDescription>Example text</DialogDescription></DialogContent>
    </Dialog>,
    close,
  ],
  [
    "the X of a drawer",
    <Sheet key="sheet" defaultOpen>
      <SheetTrigger>Open</SheetTrigger>
      <SheetContent><SheetTitle>Example</SheetTitle><SheetDescription>Example text</SheetDescription></SheetContent>
    </Sheet>,
    close,
  ],
];

it.each(CONTROLS)("gives a finger 44px around %s", (_, control, find) => {
  act(() => root.render(control));
  const classes = [...find().classList];
  expect(classes).toContain("pointer-coarse:tap-area");
  expect(classes.filter((name) => name === "relative" || name === "absolute")).toHaveLength(1);
});
