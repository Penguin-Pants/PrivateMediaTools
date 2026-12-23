// Each page of each tool must show a link back to the launcher. Run: node tests/back.e2e.cjs
// Needs Node and Playwright with Chromium. The pages get no answers from their local programs.
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { chromium } = require("playwright");

const REPO = path.resolve(__dirname, "../..");
const PAGES = [
  // page, and the elements that are one screen each
  ["sorter/media-sorter.html", "#start", "#viewer", "#done"],
  ["bulk-speed-pixelator/bulk-speed-pixelator-index.html", "#start", "#viewer", "#done"],
  ["local-video-pixelator/local-video-pixelator-index.html", "header"],
  ["final-check/final-check.html", "header"],
  ["batch-watermark/batch-watermark.html", ".side"],
  ["frame-extractor/index.html", "main"],
  ["bgremover/web/index.html", "main"],
  ["red-light-corrector/index.html", "header"],
  ["red-light-corrector/video.html", "header"],
];
const TYPES = { ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".mjs": "text/javascript", ".woff2": "font/woff2" };

async function main() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      const file = path.join(REPO, decodeURIComponent(url.pathname));
      if (url.port === "4321") return route.fulfill({ contentType: "text/html", body: "launcher" });
      if (route.request().method() !== "GET" || !fs.existsSync(file)) return route.fulfill({ status: 404, json: { error: "no program" } });
      return route.fulfill({ contentType: TYPES[path.extname(file)], body: fs.readFileSync(file) });
    });
    for (const [name, ...screens] of PAGES) {
      const address = `http://127.0.0.1:1234/${name}`;
      for (const query of ["", "?launcher=evil.example", "?launcher=4321.a@evil.example/", "?launcher=javascript:alert(1)"]) {
        await page.goto("about:blank");
        await page.goto(`${address}${query}#t=x`);
        for (const link of await page.locator(".back").all()) assert(await link.isHidden(), `${name}${query}: no link`);
      }
      await page.goto("about:blank");
      await page.goto(`${address}?launcher=4321.a-b_C#t=x`);
      for (const screen of screens) {
        const link = page.locator(`${screen} .back`);
        assert.equal(await link.getAttribute("href"), "http://127.0.0.1:4321/#a-b_C", `${name} ${screen}`);
        // Show only this screen.
        await page.evaluate(([all, one]) => { for (const s of all) document.querySelector(s).hidden = s !== one; }, [screens, screen]);
        assert(await link.isVisible(), `${name} ${screen}: the link is visible`);
        assert((await link.boundingBox()).height >= (name.startsWith("local-video") ? 36 : 44), `${name} ${screen}: the link is easy to click`);
        for (const width of [320, 1280]) {
          await page.setViewportSize({ width, height: 800 });
          const box = await link.boundingBox();
          assert(box.x >= 0 && box.x + box.width <= width, `${name} ${screen}: the link is on the screen at ${width}`);
        }
      }
      if (name.startsWith("red-light")) {
        for (const other of await page.locator("nav a").all()) assert((await other.getAttribute("href")).endsWith("?launcher=4321.a-b_C"), `${name}: photos and video keep the way back`);
      }
      await page.locator(`${screens.at(-1)} .back`).click();
      await page.waitForURL("http://127.0.0.1:4321/#a-b_C");
    }
    console.log(`PASS link back to the launcher in ${PAGES.length} pages`);
  } finally {
    await browser.close();
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
