// Only model discovery is simulated. Desk loads and saves the example through its real CLI.
const { _electron: electron } = require('playwright');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { python, until } = require('./helpers.cjs');

const desktop = path.resolve(__dirname, '..');
const dispatch = structuredClone(require('../../docs/examples/dispatch.json'));
const index = dispatch.roles.findIndex(role => role.id === 'ordinary');
// Exercise an explicitly configured role. Fresh roles have no candidates.
dispatch.roles[index].enabled = true;
dispatch.roles[index].models = [
  {tool:'codex', family:'astra', effort:'xhigh', priority:1},
  {tool:'codex', family:'sol', effort:'xhigh', priority:2},
  {tool:'agy', family:'neon', effort:'xhigh', priority:3}
];
const interpreter = JSON.parse(execFileSync(python, ['-I', '-c', 'import json, sys; print(json.dumps(sys.executable))'], {
  encoding: 'utf8', timeout: 10000, windowsHide: true
}));
const tempRoot = path.resolve(os.tmpdir());
const scratch = fs.mkdtempSync(path.join(tempRoot, 'desk-picker-'));
const home = path.join(scratch, 'records');
const config = path.join(home, 'config.json');
const savedModels = () => JSON.parse(fs.readFileSync(config, 'utf8')).dispatch.roles[index].models;
const env = {
  ...Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    /^(SYSTEMROOT|WINDIR|COMSPEC|PATHEXT|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|XDG_RUNTIME_DIR|DBUS_SESSION_BUS_ADDRESS)$/i.test(name)
  )),
  AUTOSWARM_DESK_MANAGE_SKILLS: '0', AUTOSWARM_DESK_KEEP_ENV: '1', AUTOSWARM_DESK_UPDATES: 'off',
  AUTOSWARM_DESK_LANGUAGE: 'zh', AUTOSWARM_DESK_PYTHON: interpreter,
  AUTOSWARM_DESK_USER_DATA: path.join(scratch, 'prefs'), AUTOSWARM_HOME: home,
  HOME: scratch, USERPROFILE: scratch, APPDATA: path.join(scratch, 'roaming'),
  LOCALAPPDATA: path.join(scratch, 'local'), XDG_CONFIG_HOME: path.join(scratch, 'config'),
  XDG_DATA_HOME: path.join(scratch, 'data'), HERMES_HOME: path.join(scratch, '.hermes'),
  CODEX_HOME: path.join(scratch, '.codex'), CLAUDE_CONFIG_DIR: path.join(scratch, '.claude'),
  GEMINI_HOME: path.join(scratch, '.gemini'), PATH: scratch, TMP: scratch, TEMP: scratch, TMPDIR: scratch,
  PYTHONNOUSERSITE: '1'
};

const exact = 'GPT-6.10-Astra';
const catalogs = {
  codex: { models: [{ id: exact, label: 'Astra', efforts: ['high', 'xhigh'] }, { id: 'gpt-6-sol' }] },
  agy: { models: [{ id: 'gemini-4-neon-high' }, { id: 'gemini-4-neon-xhigh' }, { id: 'gemini-4-flash-xhigh' }] },
  claude: { models: [{ id: 'opus', label: 'Claude Opus' }, { id: 'sonnet', label: 'Claude Sonnet' }] }
};

let app;
(async () => {
  try {
    fs.mkdirSync(home);
    const peer = path.join(scratch,'msp.py');
    fs.writeFileSync(peer, `import json, sys
for line in sys.stdin:
    query = json.loads(line)
    method = query['method']
    if method == 'initialized':
        continue
    assert method in ('initialize', 'model/list')
    result = {'schema':{'version':1}} if method == 'initialize' else {'models':[
        {'modelId':'native-ember','displayLabel':'Fixture Ember','variants':['medium','high']}]}
    print(json.dumps({'id':query['id'],'result':result}),flush=True)
`);
    fs.writeFileSync(config, JSON.stringify({ dispatch, providers:{muse:{command:[interpreter,peer]}} }));
    app = await electron.launch({ args: [desktop], cwd: scratch, env });
    const page = await app.firstWindow();
    page.setDefaultTimeout(12000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await until(() => page.evaluate(async () => (await window.desk?.initial())?.assistantSettings?.ready), 'local control');
    const win = await app.browserWindow(page);
    const editor = page.locator('#dispatch-editor');
    const role = editor.locator(`[data-role="${index}"]`);
    const row = i => editor.locator(`.dp-model[data-index="${i}"]`);
    const name = i => row(i).locator('input[data-key="name"][role="combobox"]');
    const options = page.locator('[role="listbox"]:visible [role="option"]:visible');
    const option = pattern => options.filter({ hasText: pattern });
    // Scope the stub to this window between load and save. The app's own handler stays installed.
    const openRole = async lists => {
      await role.waitFor();
      const source = await win.evaluateHandle((win, lists) => {
        const state = { requests: [] };
        const pending = new Promise(resolve => { state.release = resolve; });
        win.webContents.ipc.handle('desk:dispatch', async (_, home, action, tool) => {
          if (action !== 'models') throw Error('Unexpected dispatch action: ' + action);
          state.requests.push(tool);
          if (tool === 'agy') await pending;
          return lists[tool];
        });
        return state;
      }, lists);
      await role.click();
      return source;
    };
    const requested = (source, tool) => until(() => source.evaluate((state, tool) => state.requests.includes(tool), tool), tool + ' catalog');
    const save = async () => {
      await win.evaluate(win => win.webContents.ipc.removeHandler('desk:dispatch'));
      await editor.locator('[data-edit="save"]').click();
      await until(async () => (await editor.locator('.dp-status').innerText()).includes('已保存'), 'saved model choices');
    };
    await page.locator('aside [data-action="subagents"]').click();
    const source = await openRole(catalogs);
    await name(2).click();
    await requested(source, 'agy');
    await name(0).click();
    await requested(source, 'codex');
    await option(/astra/i).waitFor();
    await option(/sol/i).waitFor();
    // Finish the other row's request after Codex has opened. A subsequent IPC round trip
    // lets Chromium process the late reply before we inspect the visible list.
    await source.evaluate(state => state.release());
    await page.evaluate(async () => { await window.desk.initial(); });
    assert.equal(await option(/neon|flash/i).count(), 0);
    await option(/sol/i).click();
    assert.equal(await name(0).inputValue(), 'sol');

    await name(2).click();
    await option(/gemini-4-neon-xhigh/i).waitFor();
    await editor.locator('.dp-scroll').evaluate(el => el.dispatchEvent(new Event('scroll')));
    assert.ok(await option(/gemini-4-neon-xhigh/i).isVisible(), 'scrolling a focused input into view keeps the menu open');
    await option(/flash/i).click();
    assert.equal(await name(2).inputValue(), 'flash');
    await name(2).click();
    await name(2).fill('NEO');
    assert.equal(await option(/flash/i).count(), 0);
    await option(/neon/i).waitFor();
    await name(2).press('ArrowDown');
    await name(2).press('Enter');
    assert.equal(await name(2).inputValue(), 'neon');
    const effort = row(2).locator('[data-key="effort"]');
    await effort.click();
    await option(/^\s*high\s*$/i).click();
    assert.equal(await effort.inputValue(), 'high');
    await name(2).click();
    await option(/gemini-4-neon-high/i).waitFor();
    await name(2).press('Escape');
    await effort.click();
    await option(/xhigh/i).click();
    assert.equal(await effort.inputValue(), 'xhigh');

    await row(0).locator('[data-key="kind"]').selectOption('model');
    await name(0).click();
    await name(0).fill('aStRa');
    await option(/astra/i).click();
    assert.equal(await name(0).inputValue(), exact);
    await row(1).locator('[data-key="tool"]').selectOption('claude');
    await name(1).click();
    await requested(source, 'claude');
    await option(/opus/i).click();
    assert.equal(await name(1).inputValue(), 'opus');
    assert.deepEqual(savedModels(), dispatch.roles[index].models, 'selection only updates the draft');
    await save();
    const chosen = savedModels();
    assert.deepEqual(chosen[0], { tool: 'codex', model: exact, effort: 'xhigh', priority: 1 });
    assert.equal(chosen[1].tool, 'claude');
    assert.equal(chosen[1].family, 'opus');
    assert.deepEqual(chosen[2], { tool: 'agy', family: 'neon', effort: 'xhigh', priority: 3 });

    await editor.locator('[data-edit="reload"]').click();
    await until(() => editor.locator('[data-edit="reload"]').isEnabled(), 'settings reloaded');
    const empty = await openRole({ codex: { models: [] } });
    assert.equal(await name(0).inputValue(), exact);
    await name(0).click();
    await requested(empty, 'codex');
    await page.getByRole('listbox').getByText(/可直接输入/).waitFor();
    assert.equal(await options.count(), 0);
    await name(0).fill('Custom-Local-Model');
    await name(0).press('Tab');
    await save();
    assert.deepEqual(savedModels(), [{ ...chosen[0], model: 'Custom-Local-Model' }, chosen[1], chosen[2]]);
    // This lookup crosses the real Electron IPC, CLI parser, and MSP probe.
    const platform = row(0).locator('[data-key="tool"]');
    assert.equal(await platform.locator('option').count(), 15);
    await platform.selectOption('muse');
    await name(0).click();
    await option(/native-ember/).click();
    await row(0).locator('[data-key="effort"]').click();
    await option(/^\s*high\s*$/).click();
    await editor.locator('[data-edit="save"]').click();
    await until(() => savedModels()[0].tool === 'muse', 'MSP choice saved');
    assert.deepEqual(savedModels()[0],{tool:'muse',model:'native-ember',effort:'high',priority:1});
    assert.equal(JSON.parse(fs.readFileSync(config,'utf8')).dispatch.tools.muse, undefined);
    const calls = path.join(home, 'calls');
    assert.ok(!fs.existsSync(calls) || fs.readdirSync(calls).length === 0, 'no tasks were dispatched');
    assert.deepEqual(errors, []);
    console.log('Desk dispatch picker passed: filtering, keyboard, aliases, exact IDs, stale replies and manual entry');
  } finally {
    if (app) await app.close();
    if (path.dirname(scratch) === tempRoot && path.basename(scratch).startsWith('desk-picker-')) {
      fs.rmSync(scratch, { recursive: true, force: true, maxRetries: 4, retryDelay: 200 });
    }
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
