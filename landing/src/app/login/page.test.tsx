// @vitest-environment jsdom

import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import LoginPage from "./page";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
}));

it("renders the waitlist destination alongside Google sign-in", () => {
  const documentFragment = document.createElement("template");
  documentFragment.innerHTML = renderToStaticMarkup(<LoginPage />);
  const renderedLinks = Array.from(
    documentFragment.content.querySelectorAll("a"),
    (link) => ({ label: link.textContent?.trim(), href: link.getAttribute("href") }),
  );

  expect(renderedLinks).toContainEqual({ label: "Join the waitlist", href: "/#waitlist" });
  expect(renderedLinks).toContainEqual({ label: "Continue with Google", href: "/auth/google" });
});
