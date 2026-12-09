// One-time (or when expired) Canvas login. Opens a visible Chrome window on
// the Mac Mini's screen; you log in yourself (school SSO + 2FA).
// Only the resulting cookies are saved (state/canvas_auth.json, mode 600).
// His password is never seen or stored by ATLAS.
const { chromium } = require('playwright-core');
const fs = require('fs');
const path = require('path');

const BASE = process.env.CANVAS_BASE || 'https://canvas.instructure.com';  // your school's Canvas
const AUTH = path.join(__dirname, '..', 'state', 'canvas_auth.json');

(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: false });
  const context = await browser.newContext(fs.existsSync(AUTH) ? { storageState: AUTH } : {});
  const page = await context.newPage();
  await page.goto(BASE + '/');
  console.log('Waiting for you to finish logging in (10 min limit)...');
  const deadline = Date.now() + 10 * 60 * 1000;
  while (Date.now() < deadline) {
    try {
      const r = await context.request.get(BASE + '/api/v1/users/self', { headers: { Accept: 'application/json' } });
      if (r.ok()) {
        const me = JSON.parse((await r.text()).replace(/^while\(1\);/, ''));
        await context.storageState({ path: AUTH });
        fs.chmodSync(AUTH, 0o600);
        console.log(`Logged in as ${me.name}. Session saved.`);
        await page.setContent('<h1 style="font-family:sans-serif">ATLAS: Canvas login saved. You can close this window.</h1>');
        await new Promise((r) => setTimeout(r, 4000));
        await browser.close();
        process.exit(0);
      }
    } catch (e) { /* still logging in */ }
    await new Promise((r) => setTimeout(r, 3000));
  }
  console.log('Timed out waiting for login.');
  await browser.close();
  process.exit(1);
})();
