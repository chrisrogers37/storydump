import { expect, test, type Page } from "@playwright/test";

/**
 * Pictures of the homepage and the sample workspace, for a person to look at.
 * Nothing compares them. A picture fails only when its page doesn't open or
 * what it should show isn't there. Anyone can open them, so they show public
 * pages and invented data, never a workspace's own.
 */

/** Opens a page and waits for its heading, its fonts and every photo, also those
 *  further down, which would wait for a scroll. */
async function open(page: Page, path: string) {
  expect((await page.goto(path))?.ok()).toBe(true);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.evaluate(async () => {
    const photos = [...document.images];
    for (const photo of photos) photo.loading = "eager";
    await Promise.all([document.fonts.ready, ...photos.map((photo) => photo.decode())]);
  });
}

/** Named after the page and the window's width: `homepage-375.png`. */
async function take(page: Page, name: string, fullPage = false) {
  const { width } = page.viewportSize()!;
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
    // The sample scrolls inside its window, so the window grows until all of it shows.
    const { width, height } = page.viewportSize()!;
    const below = await page.locator("main").evaluate((main) => main.scrollHeight - main.clientHeight);
    await page.setViewportSize({ width, height: height + below });
    await take(page, `sample-${name}`);
  });
}

test("sample dialog", async ({ page }) => {
  await open(page, "/demo/queue");
  await page.getByRole("button", { name: "Reject" }).first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await take(page, "sample-dialog");
});
