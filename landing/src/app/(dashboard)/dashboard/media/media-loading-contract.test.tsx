import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import MediaLoading from "./loading";

describe("Library loading", () => {
  it("announces loading and reserves filters and cards without suggesting counts", () => {
    const markup = renderToStaticMarkup(<MediaLoading />);
    expect(markup).toContain('role="status"');
    expect(markup).toContain("Loading Library");
    expect(markup).toContain("grid-cols-2");
    expect(markup).not.toMatch(/pool|ready to post|items on this page/i);
  });
});
