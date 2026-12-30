// Build a standalone local fixture and exercise it without starting the dashboard.
// node landing/tests/owner-reads.mjs <proof.json> <output-directory> [--check]
import assert from "node:assert/strict";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const require = createRequire(import.meta.url);
const { rolldown } = await import(require.resolve("rolldown"));
const [proofPath, destination, mode] = process.argv.slice(2);
const src = resolve(import.meta.dirname, "../src");
const modules = dirname(dirname(require.resolve("react/package.json")));
const component = join(src, "components/dashboard/settings/owner-reads-preview");
const proof = JSON.parse(readFileSync(proofPath, "utf8"));
assert.deepEqual(Object.keys(proof).sort(), ["gallery", "studio"]);
const css = readFileSync(component + ".css", "utf8");
const bundle = await rolldown({
  input: "owner-reads-fixture",
  platform: "browser",
  onLog(level, log, forward) {
    // This bundle runs entirely in the browser. No server component boundary.
    if (log.code !== "MODULE_LEVEL_DIRECTIVE") forward(level, log);
  },
  resolve: { alias: { "@": src }, modules: [modules, "node_modules"] },
  transform: { define: { "process.env.NODE_ENV": '"production"' }, jsx: { runtime: "automatic" } },
  plugins: [
    {
      name: "local-fixture",
      resolveId(id) {
        if (id === "owner-reads-fixture") return id;
      },
      load(id) {
        if (id !== "owner-reads-fixture") return;
        return `import {createRoot} from "react-dom/client";
        import {createElement} from "react";
        import {OwnerReadsPreview} from ${JSON.stringify(component + ".tsx")};
        createRoot(document.querySelector("#app")).render(createElement(OwnerReadsPreview,
          {proof: JSON.parse(document.querySelector("#proof").textContent)}));`;
      },
    },
  ],
});
const { output } = await bundle.generate({ format: "iife", minify: true });
await bundle.close();
assert.equal(output.length, 1);
const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Storydump · Agent connections · Offline</title>
<style>body{margin:0;background:#f4f1ea}${css}</style></head>
<body><div id="app"></div><script id="proof" type="application/json">${JSON.stringify(proof).replaceAll("<", "\\u003c")}</script>
<script>${output[0].code.replaceAll("</script", "<\\/script")}</script></body></html>`;
mkdirSync(destination, { recursive: true });
const index = join(destination, "index.html");
writeFileSync(index, html);
console.log("Built", index);

if (mode === "--check") {
  const { chromium } = require("playwright");
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
  try {
    for (const width of [390, 1120]) {
      const page = await browser.newPage({ viewport: { width, height: 970 }, offline: true });
      page.setDefaultTimeout(3000);
      const errors = [];
      page.on("pageerror", (e) => errors.push(e.message));
      page.on("request", (request) => {
        if (!request.url().startsWith("file:")) errors.push("External request");
      });
      await page.goto(pathToFileURL(resolve(index)).href);
      const button = (name, root = page) => root.getByRole("button", { name, exact: true });
      const click = async (name, root = page) => button(name, root).click();
      const capture = async (state) => {
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await page.screenshot({ path: join(destination, state + "-" + width + ".png"), fullPage: true });
      };
      const connect = async (workspace, client) => {
        await page.locator("select").selectOption(workspace);
        await click(client);
        await click("Simulate sign-in");
        await click("Authorize read access");
        await click("Finish simulation");
      };
      await page.getByText("No connections yet").waitFor();
      assert(await button("Simulate sign-in").isDisabled());
      const stopAll = button("Stop all my connections");
      assert.equal(await stopAll.count(), 0);
      await capture("empty");
      await page.locator("select").selectOption("gallery");
      await click("Simulate sign-in");
      await page.getByText("Setup in progress").waitFor();
      assert(await stopAll.isVisible());
      await click("Cancel");
      await page.getByText("No connections yet").waitFor();
      assert.equal(await stopAll.count(), 0);
      await page.locator("select").selectOption("studio");
      await click("Simulate sign-in");
      await click("Authorize read access");
      await page.getByText("0 active").waitFor();
      await stopAll.click();
      await click("Keep access");
      assert(await button("Finish simulation").isVisible());
      await capture("pending");
      await stopAll.click();
      await click("Confirm stop");
      await page.getByRole("status").filter({ hasText: "All your connections stopped" }).waitFor();
      await page.getByText("No connections yet").waitFor();
      assert.equal(await button("Finish simulation").count(), 0);
      assert.equal(await stopAll.count(), 0);
      assert.equal(await page.locator("article").count(), 0);
      assert(await button("Simulate sign-in").isDisabled());
      await connect("studio", "Claude");
      await page.getByText("Unverified", { exact: true }).waitFor();
      await click("Read planned stories");
      await page.getByText("Scheduled", { exact: true }).waitFor();
      await page.getByText("Awaiting approval", { exact: true }).waitFor();
      await capture("verified");
      await click("Simulate error");
      await page.getByRole("alert").waitFor();
      assert.equal(await page.getByText("Scheduled", { exact: true }).count(), 0);
      await click("Read workspace status");
      await page.getByText(/Dry run · On/).waitFor();
      await connect("gallery", "Storydump CLI");
      const cli = page.getByRole("article", { name: "Storydump CLI 2" });
      await click("Read planned stories", cli);
      await cli.getByText("No matching planned Stories.").waitFor();
      await click("Revoke", cli);
      assert.equal(await cli.getByRole("button").count(), 0);
      await page.getByText("1 active").waitFor();
      await click("Simulate expiry");
      await page.getByText("Expired", { exact: true }).waitFor();
      await page.getByRole("checkbox").first().uncheck();
      await connect("studio", "Codex");
      assert.equal(await button("Read workspace status").count(), 0);
      await connect("gallery", "Storydump CLI");
      await page.locator("select").selectOption("studio");
      await click("Simulate sign-in");
      await click("Authorize read access");
      await click("Stop all my connections");
      await click("Confirm stop");
      assert.equal(await button("Finish simulation").count(), 0);
      await page.getByText("0 active").waitFor();
      assert.equal(await page.locator("article button").count(), 0);
      assert.equal(await page.getByText("Revoked", { exact: true }).count(), 3);
      await capture("stopped");
      assert.deepEqual(errors, []);
      await page.close();
      console.log("Passed offline Settings flow at", width, "px");
    }
  } finally {
    await browser.close();
  }
}
