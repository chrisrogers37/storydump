import { expect, test, type Page } from "@playwright/test";
import { SESSION_COOKIE } from "@/lib/browser-auth";
import { WORKSPACE_COOKIE } from "@/lib/workspace-selection";
import { ACCOUNT, FILE_NAME, LONG_FOLDER, POST_NAME, WORKSPACE } from "./api";

/**
 * Pictures of the homepage, the sample workspace and pages behind the sign-in,
 * for a person to look at. Nothing compares them. A picture fails only when its
 * page doesn't open or what it should show isn't there. Anyone can open them,
 * so they show public pages and invented data (`api.ts`), never a workspace's
 * own.
 */

/** Opens a page and waits for its heading, until it answers a click, and for its
 *  fonts and every photo, also those further down, which would wait for a scroll. */
async function open(page: Page, path: string) {
  expect((await page.goto(path))?.ok()).toBe(true);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  // A button shows before the page runs, and until then a click on it is lost.
  // React marks each element as it takes it over from the server's page.
  await page.waitForFunction(() => [...document.querySelectorAll("button")].every(
    (button) => Object.keys(button).some((key) => key.startsWith("__reactProps$")),
  ));
  await page.evaluate(async () => {
    const photos = [...document.images];
    for (const photo of photos) photo.loading = "eager";
    await Promise.all([document.fonts.ready, ...photos.map((photo) => photo.decode())]);
  });
}

/** The app scrolls inside its window, so the window grows until all of it shows. */
async function showAll(page: Page) {
  const { width, height } = page.viewportSize()!;
  const below = await page.locator("main").evaluate((main) => main.scrollHeight - main.clientHeight);
  await page.setViewportSize({ width, height: height + below });
}

/** Named after the page and the window's width: `homepage-375.png`. */
async function take(page: Page, name: string, fullPage = false) {
  const { width } = page.viewportSize()!;
  // Off the button it clicked, which would show as hovered.
  await page.mouse.move(0, 0);
  await page.screenshot({ path: `test-results/${name}-${width}.png`, fullPage, animations: "disabled" });
}

test("homepage", async ({ page }) => {
  await open(page, "/");
  await take(page, "homepage");
  await take(page, "homepage-whole", true);
});

for (const [name, path] of [["overview", "/demo"], ["queue", "/demo/queue"], ["calendar", "/demo/calendar"]]) {
  test(`sample ${name}`, async ({ page }) => {
    await open(page, path);
    await showAll(page);
    await take(page, `sample-${name}`);
  });
}

test("sample dialog", async ({ page }) => {
  await open(page, "/demo/queue");
  await page.getByRole("button", { name: "Reject" }).first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await take(page, "sample-dialog");
});

test.describe("signed in", () => {
  // The invented API checks no sign-in, so any value opens the pages.
  test.use({
    storageState: {
      cookies: [[SESSION_COOKIE, "invented"], [WORKSPACE_COOKIE, WORKSPACE]].map(([name, value]) => ({
        name, value, domain: "localhost", path: "/", expires: -1, httpOnly: false, secure: true, sameSite: "Lax" as const,
      })),
      origins: [],
    },
  });

  test("overview with a next step", async ({ page }) => {
    await open(page, "/dashboard");
    await expect(page.getByRole("heading", { name: /^Next step/ })).toBeVisible();
    // The page asks for this photo only once it runs.
    await page.getByRole("img", { name: POST_NAME }).evaluate((photo: HTMLImageElement) => photo.decode());
    await take(page, "overview");
  });

  test("queue and photo dialog", async ({ page }) => {
    await open(page, "/dashboard/queue");
    const view = page.getByRole("button", { name: "View Instagram post" });
    // The page asks for this photo only once its row is near the window. It can
    // draw the rows anew while it starts, and only a row that stays gets a photo.
    await expect(async () => {
      await view.scrollIntoViewIfNeeded({ timeout: 1_000 });
      await expect(page.locator('[data-preview-phase="loaded"]')).toBeVisible({ timeout: 1_000 });
    }).toPass({ timeout: 15_000 });
    await page.getByRole("img", { name: "Instagram post" }).evaluate((photo: HTMLImageElement) => photo.decode());
    await take(page, "queue");
    await view.click();
    await page.getByRole("dialog").getByRole("img").evaluate((photo: HTMLImageElement) => photo.decode());
    await take(page, "photo-dialog");
  });

  test("shortlist", async ({ page }) => {
    await open(page, `/dashboard/media?account=${ACCOUNT}&show=usable`);
    const waiting = page.getByRole("button", { name: "Show preview of Instagram post" });
    // The list, not the placeholder with the same heading.
    await expect(waiting).toHaveCount(2);
    // A photo is asked for only where it shows, and an old post's waits for a tap as well.
    await showAll(page);
    await waiting.last().click();
    await waiting.first().click();
    const photos = page.getByRole("img", { name: new RegExp(`^(Instagram post|${FILE_NAME})$`) });
    await expect(photos).toHaveCount(3);
    await page.getByRole("button", { name: "Show shortlist" }).click();
    for (const reason of ["Around this day, 2 years ago", /^Last used here on /, "Not used by Storydump yet"]) {
      await expect(page.getByText(reason)).toBeVisible();
    }
    for (const photo of await photos.all()) {
      await photo.evaluate((shown: HTMLImageElement) => shown.decode());
    }
    // From its heading on, tall enough for three picks one below the other.
    await page.setViewportSize({ width: page.viewportSize()!.width, height: 1_800 });
    await page.getByRole("heading", { name: /^Shortlist for/ }).evaluate((heading) => heading.scrollIntoView());
    await take(page, "shortlist");
  });

  test("schedule dialog", async ({ page }) => {
    await open(page, "/dashboard/media");
    await page.getByRole("button", { name: /^Schedule / }).first().click();
    const dialog = page.getByRole("dialog");
    const tomorrow = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);
    await dialog.getByLabel("When", { exact: true }).fill(`${tomorrow}T16:00`);
    // By keyboard, since the lowest window has room for one line of the list.
    await dialog.getByLabel("Repeat", { exact: true }).press("Enter");
    await page.getByRole("option", { name: "Every week" }).press("Enter");
    // The week's own list: each day in it has another.
    await expect(dialog.getByRole("region", { name: /^Already coming up/ }).getByRole("list").first()).toBeVisible();
    await dialog.evaluate((element) => element.scrollTo(0, 0));
    await take(page, "schedule-dialog");
  });

  test("folder dialog", async ({ page }) => {
    await open(page, "/dashboard/settings?tab=integrations");
    await page.getByRole("button", { name: "Add folder" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: `Open ${LONG_FOLDER}` }).click();
    await expect(dialog.getByRole("button", { name: `Use "${LONG_FOLDER}"` })).toBeVisible();
    await take(page, "folder-dialog");
  });
});
