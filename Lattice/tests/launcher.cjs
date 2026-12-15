'use strict';
// Run after build. Keep the system clipboard untouched.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { pathToFileURL } = require('node:url');

const root = path.resolve(__dirname, '../..');
const build = process.env.LATTICE_TEST_BUILD || path.join(root, 'Lattice-Windows');
(async () => {
  const browser = await chromium.launch({channel:'msedge', headless:true});
  try {
    for (const [folder, expected] of [
      [path.join(root, 'Lattice'), path.join(root, 'Lattice-Windows', 'Lattice.exe')],
      [path.join(build, 'app'), path.join(build, 'Lattice.exe')]
    ]) {
      assert.ok(fs.existsSync(expected));
      const page = await browser.newPage({viewport:{width:1080,height:665}});
      const errors = [];
      page.on('pageerror', err => errors.push(err.message));
      page.on('request', req => {
        if (req.resourceType() === 'fetch' || req.resourceType() === 'xhr') errors.push(req.url());
      });
      await page.addInitScript(() => {
        Object.defineProperty(window, 'sessionStorage', {get(){throw Error('Storage disabled')}});
        Object.defineProperty(navigator, 'clipboard', {value:{
          writeText: async value => {window.copied = value}
        }});
      });
      page.setDefaultTimeout(5000);
      await page.goto(pathToFileURL(path.join(folder,'web','index.html')).href);
      assert.equal(await page.locator('#launcherPath').textContent(), expected);
      assert.equal(await page.locator('#rail').isVisible(), false);
      assert.doesNotMatch(await page.locator('body').innerText(), /正在启动/);
      await page.locator('#copyLauncherPath').click();
      assert.equal(await page.evaluate(() => window.copied), expected);
      await page.keyboard.press('Control+n');
      await page.keyboard.press('Control+k');
      assert.deepEqual(errors, []);
      assert.equal(await page.locator('#launcherPath').isVisible(), true);
      await page.screenshot({path:path.join(root,'.work','launcher-guide.png')});
      await page.close();
      console.log('Launch guidance OK', folder);
    }
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error);process.exitCode=1});
