const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const modules = path.join(process.env.TEMP, 'spv3-browser-tools', 'node_modules');
const {chromium} = require(path.join(modules, 'playwright-core'));
const {PNG} = require(path.join(modules, 'pngjs'));
const jsQR = require(path.join(modules, 'jsqr'));
const [accountFile, origin, report] = process.argv.slice(2);

async function main() {
  const portal = new URL(origin);
  assert.equal(portal.protocol, 'https:');
  const users = JSON.parse(fs.readFileSync(accountFile, 'utf8'));
  const result = {browser:'Edge', checks:{}, wokwiActuation:'NOT_RUN'};
  let browser;
  let step = 'browser_launch';
  try {
    browser = await chromium.launch({ channel:'msedge' });
    const desktop = await browser.newPage();
    const admin = users.ADMIN;
    step = 'admin_login';
    await desktop.goto('http://127.0.0.1:5175/');
    await desktop.locator('input[autocomplete=username]').fill(admin.username);
    await desktop.locator('input[autocomplete=current-password]').fill(admin.password);
    const login = desktop.waitForResponse(r => r.url().endsWith('/api/v3/auth/login'));
    await desktop.locator('form.login-card button[type=submit], form.login-card button.primary').click();
    const loginStatus = (await login).status();
    result.checks.admin_login = loginStatus;
    assert.equal(loginStatus, 200);
    step = 'create_qr';
    const panel = desktop.locator('.extension-panel');
    const suffix = Date.now().toString().slice(-7);
    const create = panel.getByRole('button', {name:/QR/}).filter({visible:true});
    const formFields = panel.locator('input');
    await panel.getByRole('button', {name:/QR/}).waitFor();
    const count = await formFields.count();
    assert.ok(count >= 3);
    await formFields.nth(count-3).fill('BROWSER SMOKE ' + suffix);
    await formFields.nth(count-2).fill('DEMO'+suffix);
    await formFields.nth(count-1).fill(portal.origin);
    const created = desktop.waitForResponse(r => r.request().method()==='POST' && r.url().endsWith('/enrollments'));
    await create.click();
    result.checks.create = (await created).status();
    assert.equal(result.checks.create, 200);
    step = 'decode_rendered_qr';
    const qr = panel.locator('img.claim-qr');
    await qr.waitFor();
    const png = PNG.sync.read(Buffer.from((await qr.getAttribute('src')).split(',')[1], 'base64'));
    const decoded = jsQR(new Uint8ClampedArray(png.data), png.width, png.height);
    assert.ok(decoded);
    const claimUrl = new URL(decoded.data);
    assert.equal(claimUrl.origin, portal.origin);
    assert.ok(claimUrl.hash.startsWith('#claim='));
    result.checks.rendered_qr_decoded = true;
    step = 'phone_claim';
    const phone = await browser.newPage({viewport:{width:390,height:844},isMobile:true,deviceScaleFactor:2,hasTouch:true});
    await phone.goto(claimUrl.href);
    const received = phone.waitForResponse(r => r.request().method()==='POST' && r.url().endsWith('/claim'));
    await phone.locator('#confirm').click();
    result.checks.claim = (await received).status();
    assert.equal(result.checks.claim, 200);
    step = 'dashboard_claimed';
    await panel.locator('.claim-qr + p').filter({hasText:'CLAIMED'}).waitFor();
    result.checks.dashboard_claimed = true;
    step = 'claim_replay';
    const replayPage = await browser.newPage();
    await replayPage.goto(claimUrl.href);
    const [replayed] = await Promise.all([
      replayPage.waitForResponse(r => r.request().method()==='POST' && r.url().endsWith('/claim')),
      replayPage.locator('#confirm').click(),
    ]);
    result.checks.replay = replayed.status();
    assert.equal(result.checks.replay, 409);
    result.status = 'PASS';
  } catch (err) {
    result.status = 'FAIL';
    result.failedStep = step;
    result.errorType = err.name;
    process.exitCode = 1;
  } finally {
    await browser?.close();
    fs.writeFileSync(report, JSON.stringify(result,null,2)+'\n', {flag:'wx'});
    console.log(JSON.stringify(result));
  }
}
main().catch(() => { process.exitCode=1; });
