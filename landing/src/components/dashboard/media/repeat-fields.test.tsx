import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { RepeatFields } from "./repeat-fields";

/** Seven times 44px don't fit beside each other in a dialog on a phone. */
it("gives a finger the seven weekdays in one row, 44px high and as wide as the row allows", () => {
  const html = renderToStaticMarkup(
    <RepeatFields form={{ unit: "week", every: 1, days: [1] }} localAt="2027-01-04T09:00" onChange={() => {}} />,
  );
  const [, row, days] = html.match(/<fieldset class="([^"]*)">(.*?)<\/fieldset>/)!;
  expect(row.split(" ")).toEqual(expect.arrayContaining(["flex", "flex-wrap", "pointer-coarse:grid", "pointer-coarse:grid-cols-7"]));
  const buttons = [...days.matchAll(/<button[^>]* class="([^"]*)"/g)].map((match) => match[1].split(" "));
  expect(buttons).toHaveLength(7);
  for (const classes of buttons) {
    expect(classes).toEqual(expect.arrayContaining(["pointer-coarse:min-h-11", "pointer-coarse:min-w-0", "pointer-coarse:px-0"]));
    expect(classes).not.toContain("pointer-coarse:min-w-11");
  }
});
