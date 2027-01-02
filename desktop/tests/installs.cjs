// Install CLIs from the window with an offline npm: nothing is downloaded and only a scratch profile changes.
const { _electron: electron } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path'), fs = require('node:fs'), os = require('node:os');
const { python, until } = require('./helpers.cjs');
const desktop = path.resolve(__dirname, '..'), windows = process.platform === 'win32';
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'desk-installs-'));
const home = path.join(scratch, 'records'), bin = path.join(scratch, 'bin'), go = path.join(scratch, 'go'), pid = path.join(scratch, 'pid');
const packages = windows ? path.join(scratch, 'AppData', 'Roaming', 'npm') : path.join(scratch, '.npm-global', 'bin');
for (const folder of [home, bin, packages]) fs.mkdirSync(folder, { recursive: true });

function command(folder, name, argv) {
  const line = argv.map(part => `"${part}"`).join(' ');
  fs.writeFileSync(path.join(folder, windows ? name + '.cmd' : name), windows ? `@${line} %*\r\n` : `#!/bin/sh\nexec ${line} "$@"\n`, { mode: 0o755 });
}
// CodeBuddy's package fails. DeepSeek Harness's waits for the test, then adds a working `dsh`.
const npm = path.join(scratch, 'npm.cjs'), version = path.join(scratch, 'version.cjs');
fs.writeFileSync(version, `console.log(process.argv[2]);`);
fs.writeFileSync(npm, `
const fs = require('node:fs');
console.log('fake npm ' + process.argv.slice(2).join(' '));
if (process.argv.at(-1).includes('codebuddy')) { console.error('npm error <b>EACCES</b>'); process.exit(1); }
fs.writeFileSync(${JSON.stringify(pid)}, String(process.pid));
const timer = setInterval(() => {
  if (!fs.existsSync(${JSON.stringify(go)})) return;
  clearInterval(timer);
  fs.renameSync(${JSON.stringify(path.join(scratch, windows ? 'dsh.cmd' : 'dsh'))}, ${JSON.stringify(path.join(packages, windows ? 'dsh.cmd' : 'dsh'))});
  console.log('added 1 package');
}, 50);
`);
command(bin, 'npm', [process.execPath, npm]);
command(bin, 'node', [process.execPath, version, 'v24.22.3']);
command(scratch, 'dsh', [process.execPath, version, '0.4.0']);

const system = windows ? [path.join(process.env.SystemRoot, 'System32'), path.join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0')] : ['/usr/bin', '/bin'];
const env = { ...Object.fromEntries(Object.entries(process.env).filter(([name]) => name.toUpperCase() !== 'PATH')),
  PATH: [bin, ...system].join(path.delimiter), AUTOSWARM_DESK_KEEP_ENV: '1', AUTOSWARM_DESK_MANAGE_SKILLS: '0', AUTOSWARM_DESK_LANGUAGE: 'zh',
  AUTOSWARM_HOME: home, AUTOSWARM_DESK_PYTHON: python, AUTOSWARM_DESK_USER_DATA: path.join(scratch, 'prefs'),
  HOME: scratch, USERPROFILE: scratch, APPDATA: path.join(scratch, 'AppData', 'Roaming'), LOCALAPPDATA: path.join(scratch, 'AppData', 'Local') };
delete env.ELECTRON_RUN_AS_NODE;
const alive = id => { try { process.kill(id, 0); return true; } catch { return false; } };
let app;
(async () => {
  const errors = [];
  try {
    app = await electron.launch({ args: [desktop], env });
    const page = await app.firstWindow();
    page.on('pageerror', e => errors.push(e.message));
    page.setDefaultTimeout(20000);
    const row = id => page.locator(`main [data-install="${id}"]`), press = (id, action) => row(id).locator(`[data-install-action="${action}"]`).click();
    const state = (id, value) => until(async () => await row(id).getAttribute('data-state') === value, `${id} ${value || 'idle'}`);
    await until(() => page.evaluate(async () => (await window.desk?.initial())?.available), 'installed agents');
    assert.equal(await page.locator('aside [data-action="installs"]').count(), 0);
    // Quota results that arrive late must not move the install buttons while they're in use.
    const win = await app.browserWindow(page), top = () => page.evaluate(() => document.getElementById('quota-installs').getBoundingClientRect().top);
    await win.evaluate(win => win.webContents.ipc.handle('desk:dispatch', () => new Promise(resolve => { win.finishQuota = () => resolve({ pools: [], usage: [] }); })));
    await page.locator('aside [data-action="quota"]').click();
    await row('dsh').waitFor();
    await page.locator('main [data-action="quota-installs"]').click();
    const before = await top();
    assert.equal(await page.locator('.q-usage').count(), 0);
    await win.evaluate(win => { win.webContents.ipc.removeHandler('desk:dispatch'); win.finishQuota(); });
    await page.locator('.q-usage').waitFor();
    assert.ok(Math.abs(await top() - before) < 2, `The install section moved from ${before} to ${await top()}`);
    assert.equal(await page.locator('main [data-install]').count(), 14);
    assert.match(await row('dsh').innerText(), /npm install -g @deepseek-ai\/dsh/);
    assert.match(await row('claude-code').innerText(), /https:\/\/claude\.ai\/install\./);

    await page.setViewportSize({ width: 1200, height: 420 });
    await page.locator('.conversation-scroll').evaluate(el => { el.scrollTop = 0; });
    assert.equal(await page.evaluate(() => document.getElementById('quota-installs').getBoundingClientRect().top > document.querySelector('.conversation-scroll').getBoundingClientRect().bottom), true);
    await page.locator('main [data-action="quota-installs"]').click();
    await until(async () => page.evaluate(() => {
      const pane = document.querySelector('.conversation-scroll'), section = document.getElementById('quota-installs');
      if (!pane || !section) return false;
      const p = pane.getBoundingClientRect(), s = section.getBoundingClientRect();
      return s.top >= p.top - 2 && s.top < p.bottom - 20;
    }), 'install section scrolled into view');
    assert.equal(await page.evaluate(() => document.activeElement?.id), 'quota-installs');
    await page.setViewportSize({ width: 1200, height: 800 });

    await press('dsh', 'start');
    await until(async () => (await row('dsh').locator('.install-output').count()) && (await row('dsh').locator('.install-output').innerText()).includes('fake npm install -g @deepseek-ai/dsh'), 'live output');
    assert.equal(await row('dsh').getAttribute('data-state'), 'running');
    await page.locator('main [data-action="quota-refresh"]').click();
    await page.locator('main [data-action="quota-refresh"]:enabled').waitFor();
    assert.equal(await row('dsh').getAttribute('data-state'), 'running');
    assert.match(await row('dsh').locator('.install-output').innerText(), /fake npm install -g @deepseek-ai\/dsh/);
    await press('codebuddy', 'start');
    await state('codebuddy', 'queued');
    await press('codebuddy', 'cancel');
    await state('codebuddy', '');
    const running = Number(await until(() => fs.existsSync(pid) && fs.readFileSync(pid, 'utf8'), 'the installer'));
    assert.ok(alive(running));
    await press('dsh', 'cancel');
    await state('dsh', '');
    await until(() => !alive(running), 'the cancelled installer to stop');
    assert.ok(!fs.existsSync(path.join(packages, windows ? 'dsh.cmd' : 'dsh')));

    fs.writeFileSync(go, '');
    await press('dsh', 'start');
    await state('dsh', 'installed');
    assert.match(await row('dsh').innerText(), /dsh web/);
    assert.deepEqual(await page.evaluate(async () => (await window.desk.initial()).available.dsh), { available: true, version: '0.4.0' });

    await press('codebuddy', 'start');
    await state('codebuddy', 'failed');
    assert.match(await row('codebuddy').locator('.install-error').innerText(), /安装命令没有成功（退出代码 1）/);
    assert.match(await row('codebuddy').locator('.install-output').textContent(), /npm error <b>EACCES<\/b>/);
    assert.equal(await row('codebuddy').locator('.install-output b').count(), 0);
    assert.equal(await row('codebuddy').locator('[data-install-action="start"]').isEnabled(), true);

    await page.locator('main [data-action="installs-refresh"]').click();
    await page.locator('main [data-action="installs-refresh"]:enabled').waitFor();
    assert.equal(await row('dsh').getAttribute('data-state'), 'installed');
    assert.ok(await page.evaluate(() => window.desk.install('unknown', 'start').then(() => false, () => true)));
    await page.evaluate(() => window.desk.demo());
    await page.locator('.demo-banner').waitFor();
    assert.equal(await page.locator('aside [data-action="quota"], aside [data-action="installs"]').count(), 0);
    assert.ok(await page.evaluate(() => window.desk.install('dsh', 'start').then(() => false, () => true)));
    assert.deepEqual(errors, []);
    console.log('Desk install checks passed: queue, live output, cancel, success, failure and demo isolation');
  } finally {
    if (app) await app.close();
    if (path.dirname(scratch) === os.tmpdir() && path.basename(scratch).startsWith('desk-installs-')) fs.rmSync(scratch, { recursive: true, force: true, maxRetries: 4, retryDelay: 200 });
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
