import { defineConfig } from "@playwright/test";

/**
 * The windows in which `pictures/` photographs the site, for the workflow
 * `phone-pictures.yml`. The site has to be built first: this starts it.
 */
export default defineConfig({
  testDir: "pictures",
  globalSetup: "./pictures/api.ts",
  reporter: "list",
  expect: { timeout: 15_000 },
  use: {
    baseURL: "http://localhost:3000",
    channel: "chrome",
    launchOptions: { chromiumSandbox: true },
    reducedMotion: "reduce",
    screenshot: "only-on-failure",
  },
  projects: [
    // With a touch screen: `pointer-coarse:` asks what taps, not how wide the window is.
    { name: "phone", use: { viewport: { width: 375, height: 812 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true } },
    { name: "wide", use: { viewport: { width: 1440, height: 900 } } },
    // A laptop zoomed in to 400%, where even a short dialog is longer than the window.
    { name: "zoomed", grep: /dialog/, use: { viewport: { width: 320, height: 180 }, deviceScaleFactor: 4 } },
  ],
  webServer: { command: "npm run start", url: "http://localhost:3000" },
});
