import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { deriveSummary, type RecentOutcomes } from "@/lib/dashboard-payloads";
import { AnalyticsCards } from "./analytics-cards";

const drawn = (over: Partial<RecentOutcomes> = {}) =>
  renderToStaticMarkup(
    <AnalyticsCards summary={deriveSummary({ days: 30, posted: 6, failed: 0, skipped: 2, rejected: 1, ...over })} />,
  );

describe("AnalyticsCards", () => {
  it.each<[string, Partial<RecentOutcomes>, string]>([
    ["over the days the page names", {}, "0.2/day avg"],
    ["over a younger workspace's own days, and says how many", { days: 14 }, "0.4/day avg over 14 days"],
    ["on the first day", { days: 1 }, "6.0/day avg over 1 day"],
    ["without rounding a post away", { posted: 1 }, "under 0.1/day avg"],
    ["with nothing posted", { posted: 0 }, "0.0/day avg"],
  ])("averages %s", (_, over, said) => {
    expect(drawn(over)).toContain(`>${said}<`);
  });

  it("draws nothing where the API sends no figures", () => {
    expect(renderToStaticMarkup(<AnalyticsCards summary={deriveSummary(undefined)} />)).toBe("");
  });
});
