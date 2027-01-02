// The quota page fills in platform by platform. Offline: Claude Code's sample file answers at once, a fake agy when told to.
const { _electron: electron } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path'), fs = require('node:fs'), os = require('node:os');
const { python, until } = require('./helpers.cjs');
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'desk-quota-'));
const home = path.join(scratch, 'records'), go = path.join(scratch, 'go'), agy = path.join(scratch, 'agy.py'), claudeHome = path.join(scratch, '.claude');
for (const folder of [home, claudeHome]) fs.mkdirSync(folder);
fs.writeFileSync(agy, `
import json, os, sys, time
while not os.path.exists(${JSON.stringify(go)}):
    time.sleep(0.05)
if sys.argv[1:] == ["models"]:
    print("gemini-9-fixture\\tFixture")
else:
    print(json.dumps({"command": {"data": {"groups": [
        {"display_name": "Gemini", "buckets": [{"bucket_id": "gemini-weekly", "remaining_fraction": 0.62}]},
        {"display_name": "Claude", "buckets": [{"bucket_id": "3p-weekly", "remaining_fraction": 0.35}]}]}}}))
`);
fs.writeFileSync(path.join(claudeHome, 'autoswarm-statusline.json'), JSON.stringify({ rate_limits: { five_hour: { used_percentage: 20, resets_at: Date.now() / 1000 + 3600 } } }));
const plan = { enabled: true, billing: 'plan' };
fs.writeFileSync(path.join(home, 'config.json'), JSON.stringify({ dispatch: { roles: [{ id: 'lead', models: [{ tool: 'lead' }] }], tools: { agy: plan, claude: plan } },
  providers: { antigravity: { command: [python, agy] }, 'claude-code': { command: [python, '-c', ''] } } }));
const env = { ...process.env, AUTOSWARM_DESK_MANAGE_SKILLS: '0', AUTOSWARM_DESK_LANGUAGE: 'zh', AUTOSWARM_HOME: home, AUTOSWARM_DESK_PYTHON: python,
  AUTOSWARM_DESK_USER_DATA: path.join(scratch, 'prefs'), HOME: scratch, USERPROFILE: scratch,
  CODEX_HOME: path.join(scratch, '.codex'), CLAUDE_CONFIG_DIR: claudeHome, GEMINI_HOME: path.join(scratch, '.gemini') };
delete env.ELECTRON_RUN_AS_NODE;
let app;
(async () => {
  const errors = [];
  try {
    app = await electron.launch({ args: [path.resolve(__dirname, '..')], env });
    const page = await app.firstWindow();
    page.on('pageerror', e => errors.push(e.message));
    const open = async () => {
      await until(() => page.evaluate(async () => (await window.desk?.initial())?.assistantSettings?.ready), 'local control');
      await page.locator('aside [data-action="quota"]').click();
    };
    const look = () => page.evaluate(() => ({ status: document.querySelector('.q-actions [role="status"]')?.textContent,
      rows: Object.fromEntries([...document.querySelectorAll('.q-row:not(.q-head)')].map(row => [row.querySelector('b').textContent, row.textContent.replace(/\s+/g, ' ')])) }));
    const gemini = 'Antigravity · Gemini', third = 'Antigravity · Claude', claude = 'Claude Code';

    await open();
    await until(async () => /80%/.test((await look()).rows[claude]), 'the platform that answers at once');
    const partial = await look();
    assert.equal(partial.status, '正在查询 Antigravity…');
    assert.match(partial.rows[claude], /可派发/);
    for (const name of [gemini, third]) { assert.match(partial.rows[name], /正在查询…/); assert.doesNotMatch(partial.rows[name], /%/); }
    fs.writeFileSync(go, '');
    await until(async () => /^更新于/.test((await look()).status), 'the slower platform');
    const full = await look();
    assert.match(full.rows[gemini], /可派发.*62%/);
    assert.match(full.rows[third], /可派发.*35%/);
    assert.match(full.rows[claude], /80%/);

    // A new window starts from the last readings instead of an empty page.
    fs.rmSync(go);
    await page.reload();
    await open();
    await until(async () => /可派发/.test((await look()).rows[claude]), 'the next visit');
    const again = await look();
    assert.match(again.rows[gemini], /正在查询….* 的读数.*62%/);
    if (process.env.DESK_QUOTA_SHOT) await page.screenshot({ path: process.env.DESK_QUOTA_SHOT });
    fs.writeFileSync(go, '');
    await until(async () => /^更新于/.test((await look()).status), 'fresh readings');
    assert.match((await look()).rows[gemini], /可派发.*62%/);
    assert.deepEqual(errors, []);
    console.log('Desk quota checks passed: each platform on its own, last readings on the next visit');
  } finally {
    fs.writeFileSync(go, '');
    await app?.close();
    fs.rmSync(scratch, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
