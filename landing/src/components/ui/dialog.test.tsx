// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle, DialogTrigger } from "./dialog";

/**
 * What is in a long dialog scrolls, and its buttons stay at the lower edge.
 * There is no layout here, so these read the classes that take part in it:
 * without any one of them the buttons scroll away, or the text shows past them.
 */
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  act(() => root.render(
    <Dialog defaultOpen>
      <DialogTrigger>Edit</DialogTrigger>
      <DialogContent>
        <DialogTitle>Example</DialogTitle>
        <DialogDescription>Example text</DialogDescription>
        <form>
          <DialogFooter><button type="submit">Save</button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>,
  ));
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

const classesOf = (slot: string) => [...document.querySelector(`[data-slot="${slot}"]`)!.classList];

it("is never taller than the window, on the dashboard and off it", () => {
  // No `PortalScope` here, as in the sample workspace.
  expect(classesOf("dialog-content")).toEqual(expect.arrayContaining(["max-h-[calc(100dvh-2rem)]", "overflow-y-auto"]));
});

it("keeps its buttons at the lower edge while the rest scrolls", () => {
  expect(classesOf("dialog-footer")).toEqual(expect.arrayContaining(["sticky", "bottom-0", "bg-background"]));
  // A grid item can't leave its own row, so in a grid nothing would stick.
  expect(classesOf("dialog-content")).toEqual(expect.arrayContaining(["flex", "flex-col"]));
  expect(classesOf("dialog-content")).not.toContain("grid");
});

it("scrolls what takes focus clear of the buttons", () => {
  expect(classesOf("dialog-content")).toEqual(expect.arrayContaining(["scroll-pb-48", "sm:scroll-pb-20"]));
});
