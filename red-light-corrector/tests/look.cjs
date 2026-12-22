'use strict';
const assert = require('node:assert/strict');
const { resolve } = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');

// The photo page opens from disk, so this test opens the built pages from disk.
async function test() {
  const folder = process.env.RLC_APP_FOLDER || resolve(__dirname, '../dist/red-light-corrector');
  const browser = await chromium.launch({ executablePath: process.env.RLC_CHROMIUM_PATH });
  try {
    // The pages must stay dark when the browser asks for a light theme.
    const page = await browser.newPage({ colorScheme: 'light' });
    const problems = [];
    page.on('console', (message) => ['error', 'warning'].includes(message.type()) && problems.push(message.text()));
    page.on('pageerror', (error) => problems.push(error.message));
    page.on('requestfailed', (request) => problems.push('Not loaded: ' + request.url()));
    for (const name of ['index.html', 'video.html']) {
      await page.goto(pathToFileURL(resolve(folder, name)).href);
      const look = await page.evaluate(async () => {
        await document.fonts.ready;
        const style = (selector) => getComputedStyle(document.querySelector(selector));
        return {
          fonts: [...document.fonts].filter((font) => font.status === 'loaded').map((font) => font.family.replaceAll('"', '')).sort(),
          page: style('html').backgroundColor,
          scheme: style('html').colorScheme,
          compare: ['.workspace', 'figure'].map((selector) => style(selector).backgroundColor),
        };
      });
      assert.deepEqual(look.fonts, ['Inter', 'Rajdhani'], name);
      assert.equal(look.page, 'rgb(21, 16, 25)');
      assert.equal(look.scheme, 'dark');
      for (const color of look.compare) assert.match(color, /^rgb\((\d+), \1, \1\)$/, 'The area around the picture must be pure gray.');
      // Show the video app also from disk, to measure its layout.
      await page.evaluate(() => document.querySelector('#video-app')?.removeAttribute('hidden'));
      for (const width of [320, 768, 1024, 1440]) {
        await page.setViewportSize({ width, height: 900 });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), name + ' scrolls sideways at ' + width);
      }
    }
    assert.deepEqual(problems, []);
  } finally {
    await browser.close();
  }
}

test().catch((error) => {
  process.stderr.write(error.stack + '\n');
  process.exitCode = 1;
});
