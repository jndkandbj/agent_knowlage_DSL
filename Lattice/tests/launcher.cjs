'use strict';
// Run from source. Keep the system clipboard untouched.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { pathToFileURL } = require('node:url');

const root = path.resolve(__dirname, '../..');
const command = 'python -m pip install -r requirements.txt\npython app.py';
(async () => {
  fs.mkdirSync(path.join(root, '.work'), {recursive:true});
  const browser = await chromium.launch({channel:'msedge', headless:true});
  try {
    for (const storageDisabled of [false, true]) {
      const folder = path.join(root, 'Lattice');
      const page = await browser.newPage({viewport:{width:1080,height:665}});
      const errors = [];
      page.on('pageerror', err => errors.push(err.message));
      page.on('request', req => {
        if (req.resourceType() === 'fetch' || req.resourceType() === 'xhr') errors.push(req.url());
      });
      await page.addInitScript(disabled => {
        if(disabled)Object.defineProperty(window, 'sessionStorage', {get(){throw Error('Storage disabled')}});
        Object.defineProperty(navigator, 'clipboard', {value:{
          writeText: async value => {window.copied = value}
        }});
      }, storageDisabled);
      page.setDefaultTimeout(5000);
      await page.goto(pathToFileURL(path.join(folder,'web','index.html')).href);
      assert.equal(await page.locator('#launcherCommand').textContent(), command);
      assert.equal(await page.locator('#rail').isVisible(), false);
      assert.doesNotMatch(await page.locator('body').innerText(), /正在启动/);
      assert.match(await page.locator('body').innerText(), /http:\/\/127\.0\.0\.1:端口\/#令牌/);
      assert.doesNotMatch(await page.locator('body').innerText(), /Lattice\.exe/);
      await page.locator('#copyLauncherCommand').click();
      assert.equal(await page.evaluate(() => window.copied), command);
      await page.keyboard.press('Control+n');
      await page.keyboard.press('Control+k');
      assert.deepEqual(errors, []);
      assert.equal(await page.locator('#launcherCommand').isVisible(), true);
      await page.screenshot({path:path.join(root,'.work','launcher-guide.png')});
      await page.close();
      console.log('Web launch guidance OK, storage disabled:', storageDisabled);
    }
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error);process.exitCode=1});
