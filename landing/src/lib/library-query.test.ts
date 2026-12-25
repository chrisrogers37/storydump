import { describe, expect, it } from "vitest";
import { filtersFromForm, isPreviousLibraryVisit, libraryHref, libraryParams, libraryRead, readLibraryQuery } from "./library-query";

describe("Library URL", () => {
  it("keeps exact labels, order and the scope-bearing cursor", () => {
    const query = readLibraryQuery({ category: " É & Rocks ", provider: "gdrive", limit: "24", cursor: "c_1" });
    expect(libraryParams(query.filters, query.cursor)).toBe("?provider=gdrive&category=+%C3%89+%26+Rocks+&limit=24&cursor=c_1");
  });
  it("rejects a stale or malformed URL without silently broadening it", () => {
    expect(readLibraryQuery({ cursor: ["first", "next"], category: "Trips" })).toEqual({ filters: { category: "Trips" }, error: "cursor" });
    expect(readLibraryQuery({ date: "added", from: "2026-02-30" }).error).toBe("filters");
    expect(readLibraryQuery({ date: "original", from: "2026-03-02", to: "2026-03-02" }).error).toBe("filters");
    expect(readLibraryQuery({ date: "original", from: "2024-02-29" }).error).toBeUndefined();
    expect(readLibraryQuery({ date: "unknown", from: "2024-02-29" }).error).toBe("filters");
  });
  it("lists the rejected items alone", () => {
    expect(readLibraryQuery({ use: "workspace_rejected" })).toEqual({ filters: { use: "workspace_rejected" }, cursor: undefined });
    expect(readLibraryQuery({ use: "rejected" }).error).toBe("filters");
  });
  it("accepts long exact values within both limits and refuses overlong URLs", () => {
    const form = new FormData();
    form.set("category", "É" + "a".repeat(4094) + "B");
    expect(filtersFromForm(form).error).toBeUndefined();
    form.set("category", "a".repeat(4097));
    expect(filtersFromForm(form).error).toBe("length");
    form.set("category", "漢".repeat(1900));
    expect(filtersFromForm(form).error).toBe("length");
  });
  it("starts Apply at a fresh cursor and drops inapplicable dates", () => {
    const form = new FormData();
    form.set("date", "unknown");
    form.set("from", "2025-01-01");
    expect(libraryHref(filtersFromForm(form).filters)).toBe("/dashboard/media?date=unknown");
  });
});

it("recovers Previous from a native navigation only within the same filtered history", () => {
  const origin = "https://fixture.example.test";
  const root = "/dashboard/media?category=Trips&cursor=";
  expect(isPreviousLibraryVisit(origin + root + "old", root + "new", root + "first", origin)).toBe(true);
  expect(isPreviousLibraryVisit(origin + root + "old", root + "first", root + "first", origin)).toBe(false);
  expect(isPreviousLibraryVisit(origin + root + "new", root + "new", root + "first", origin)).toBe(false);
  expect(isPreviousLibraryVisit("https://other.example.test" + root + "old", root + "new", root + "first", origin)).toBe(false);
  expect(isPreviousLibraryVisit(origin + root + "old", root.replace("Trips", "Shores") + "new", root + "first", origin)).toBe(false);
});

it("carries the account to check through the Library's links and refuses one that is not an id", () => {
  const account = "11111111-1111-4111-8111-111111111111";
  const form = new FormData();
  form.set("kind", "image");
  form.set("account", account);
  expect(libraryHref(filtersFromForm(form).filters, "c_1")).toBe(`/dashboard/media?kind=image&account=${account}&cursor=c_1`);
  expect(readLibraryQuery({ account: "someone" }).error).toBe("filters");
});

describe("showing only what the chosen account can use", () => {
  const account = "11111111-1111-4111-8111-111111111111";

  it("is part of the link, and reaches the read as the account to filter by", () => {
    const form = new FormData();
    form.set("kind", "image");
    form.set("account", account);
    form.set("show", "usable");
    const { filters } = filtersFromForm(form);
    expect(libraryHref(filters, "c_1")).toBe(`/dashboard/media?kind=image&account=${account}&show=usable&cursor=c_1`);
    expect(libraryRead({ filters, cursor: "c_1" })).toBe(`library?kind=image&cursor=c_1&usable_on=${account}`);
    expect(libraryRead({ filters: { account, show: "usable" } })).toBe(`library?usable_on=${account}`);
  });

  it("leaves a chosen account out of the read when nothing is to be hidden", () => {
    expect(libraryRead({ filters: { kind: "image", account } })).toBe("library?kind=image");
  });

  it("means nothing without an account", () => {
    expect(readLibraryQuery({ show: "usable" }).error).toBe("filters");
    expect(readLibraryQuery({ show: "all", account }).error).toBe("filters");
    const form = new FormData();
    form.set("show", "usable");
    form.set("account", "");
    expect(filtersFromForm(form)).toEqual({ filters: {}, cursor: undefined });
  });
});
