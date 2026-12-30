// @vitest-environment jsdom

/** Choosing whose month the Calendar shows. */

import { act, use, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CalendarAccountSelect } from "./calendar-account-select";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const ACCOUNTS = [{ id: "a1", name: "Example Co" }, { id: "a2", name: "Second Example" }];
let host: HTMLDivElement;
let root: Root;

const draw = (account: string | null, day: string | null = null) =>
  act(() => root.render(
    <CalendarAccountSelect accounts={ACCOUNTS} account={account} month={{ year: 2026, month: 10 }} day={day} />,
  ));
const field = () => host.querySelector("select")!;
/** Awaited, as React asks for when what is chosen has to be read first. */
const choose = (id: string) => act(async () => {
  Reflect.set(HTMLSelectElement.prototype, "value", id, field());
  field().dispatchEvent(new Event("change", { bubbles: true }));
});

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  push.mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

it("lists all accounts first, then each by its name, and shows the one in the address", () => {
  draw("a2");
  expect(field().getAttribute("aria-label")).toBe("Instagram account");
  expect([...field().options].map((option) => option.text)).toEqual([
    "All accounts", "Example Co", "Second Example",
  ]);
  expect(field().value).toBe("a2");
  // Back to an address without an account.
  draw(null);
  expect(field().value).toBe("");
});

it("puts the choice in the address, with the month and the day that are open", async () => {
  draw(null, "2026-10-20");
  await choose("a2");
  expect(push).toHaveBeenLastCalledWith("?month=2026-10&account=a2&day=2026-10-20", { scroll: false });
  draw("a2");
  await choose("");
  expect(push).toHaveBeenLastCalledWith("?month=2026-10", { scroll: false });
});

it("shows the choice while its month is on the way", async () => {
  let arrive: (account: string) => void = () => {};
  const next = new Promise<string>((resolve) => { arrive = resolve; });
  /** As the site does it: the page stays until the next one has been read. */
  function Site() {
    const [reading, read] = useState<Promise<string> | null>(null);
    push.mockImplementation(() => read(next));
    return (
      <CalendarAccountSelect accounts={ACCOUNTS} account={reading && use(reading)}
        month={{ year: 2026, month: 10 }} day={null} />
    );
  }
  act(() => root.render(<Site />));
  await choose("a2");
  expect(field().value).toBe("a2");
  expect(field().getAttribute("aria-busy")).toBe("true");
  await act(async () => arrive("a2"));
  expect(field().value).toBe("a2");
  expect(field().getAttribute("aria-busy")).toBe("false");
});
