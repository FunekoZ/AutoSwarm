// Exercise the role editor, the saved dispatch settings and the offline CLI together.
const { _electron: electron } = require('playwright');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { python, until } = require('./helpers.cjs');

const desktop = path.resolve(__dirname, '..');
const root = path.dirname(desktop);
const defaults = require('../../docs/examples/dispatch.json').roles;
const interpreter = JSON.parse(execFileSync(python, ['-I', '-c', 'import json, sys; print(json.dumps(sys.executable))'], {
  encoding: 'utf8', timeout: 10000, windowsHide: true
}));
const tempRoot = path.resolve(os.tmpdir());
const scratch = fs.mkdtempSync(path.join(tempRoot, 'desk-role-editor-'));
const home = path.join(scratch, 'records');
const config = path.join(home, 'config.json');
const initial = {
  roles: [
    { id: 'lead', name: '测试主智能体', what: '综合测试结果', fallback: 'lead', models: [{ tool: 'lead', priority: 1 }] },
    { id: 'planner', name: '测试规划员', what: '安排虚构任务', fallback: 'ask', models: [
      { tool: 'lead', priority: 2 },
      { tool: 'codex', family: 'fixture-plan', effort: 'high', priority: 5 },
      { tool: 'claude', model: 'fixture-review', priority: 5 }
    ] },
    { id: 'ordinary', name: '测试执行员', what: '执行普通测试任务', fallback: 'lead', models: [{ tool: 'lead', priority: 1 }] }
  ],
  tools: {
    codex: { enabled: false, billing: 'plan', models_off: ['fixture-off'] },
    agy: { enabled: false, billing: 'metered' },
    claude: { enabled: false, billing: 'metered' }
  },
  limits: { codex: { stop_5h: 8, stop_weekly: 13 }, claude: { stop_weekly: 22 } },
  ask_first: '测试专用确认规则。'
};
const initialIds = initial.roles.map(role => role.id);
const initialNames = initial.roles.map(role => role.name);
const readDispatch = () => JSON.parse(fs.readFileSync(config, 'utf8')).dispatch;
const systemEnv = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
  /^(SYSTEMROOT|WINDIR|COMSPEC|PATHEXT|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|XDG_RUNTIME_DIR|DBUS_SESSION_BUS_ADDRESS)$/i.test(name)
));
const env = {
  ...systemEnv,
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

function rolesCli(...args) {
  const reply = JSON.parse(execFileSync(interpreter, ['-m', 'autoswarm', '--home', home, 'roles', ...args], {
    cwd: scratch, env: { ...env, PYTHONPATH: path.join(root, 'src'), PYTHONIOENCODING: 'utf8', PYTHONDONTWRITEBYTECODE: '1' },
    encoding: 'utf8', timeout: 12000, windowsHide: true
  }));
  assert.equal(reply.ok, true, `roles ${args.join(' ')}`);
  return reply.data;
}
const summary = () => rolesCli('--summary').roles;
const ids = roles => roles.map(role => role.id);

async function confirm(page, button, accept) {
  let response;
  const respond = dialog => { response = accept ? dialog.accept() : dialog.dismiss(); };
  page.once('dialog', respond);
  try {
    const [dialog] = await Promise.all([page.waitForEvent('dialog'), button.click()]);
    await response;
    assert.equal(dialog.type(), 'confirm');
  } finally {
    page.off('dialog', respond);
  }
}

async function drag(page, handle, target) {
  await target.scrollIntoViewIfNeeded();
  await handle.scrollIntoViewIfNeeded();
  const [source, destination] = await Promise.all([handle.boundingBox(), target.boundingBox()]);
  assert.ok(source && destination, 'the drag handle and target row are visible');
  const x = destination.x + destination.width / 2;
  const y = destination.y + destination.height / 2;
  await page.mouse.move(source.x + source.width / 2, source.y + source.height / 2);
  await page.mouse.down();
  await page.mouse.move(x, y, { steps: 12 });
  // Chromium needs a second move over the target to emit dragover reliably.
  await page.mouse.move(x + 1, y);
  await page.mouse.up();
}

let app;
(async () => {
  try {
    fs.mkdirSync(home);
    fs.writeFileSync(config, JSON.stringify({ dispatch: initial }));
    app = await electron.launch({ args: [desktop], cwd: scratch, env });
    const page = await app.firstWindow();
    page.setDefaultTimeout(12000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));

    const editor = page.locator('#dispatch-editor');
    const edit = action => editor.locator(`[data-edit="${action}"]`);
    const field = name => editor.locator(`[data-field="${name}"]`);
    const role = index => editor.locator(`[data-role="${index}"]`);
    const roleRow = index => editor.locator(`.dp-role-row[data-index="${index}"]`);
    const candidate = index => editor.locator(`.dp-model[data-index="${index}"]`);
    const enabled = index => roleRow(index).locator('[data-enabled]');
    const roleNames = async () => (await editor.locator('[data-role]').allInnerTexts()).map(name => name.trim());
    const modelOrder = () => editor.locator('.dp-model').evaluateAll(rows => rows.map(row => [
      row.querySelector('[data-key="tool"]').value, Number(row.querySelector('[data-key="priority"]').value)
    ]));
    const save = async () => {
      await edit('save').click();
      await until(async () => (await editor.locator('.dp-status').innerText()).includes('已保存'), 'role settings saved');
    };
    const reload = async () => {
      await edit('reload').click();
      await until(() => edit('reload').isEnabled(), 'role settings reloaded');
    };

    await until(() => page.evaluate(async () => (await window.desk?.initial())?.assistantSettings?.ready), 'local control');
    await page.locator('aside [data-action="subagents"]').click();
    await role(2).waitFor();
    assert.deepEqual(await roleNames(), initialNames);
    assert.ok(await enabled(1).isChecked(), 'an old role with no enabled field is checked');
    assert.equal(await roleRow(0).locator('[data-enabled]:enabled:visible').count(), 0, 'lead cannot be disabled');
    if (await enabled(0).count()) assert.ok(await enabled(0).isChecked());
    assert.equal(await editor.locator('[data-edit="delete-role"]:enabled:visible').count(), 0, 'lead cannot be deleted');
    assert.ok(await candidate(0).locator('[data-edit="remove"]').isDisabled(), 'the last candidate cannot be removed');

    const newName = '轨迹校验员';
    const renamed = '轨迹复核员';
    const what = '在测试轨迹需要独立复核时选用。';
    const guide = '# 轨迹复核\n\n逐条核对测试轨迹并报告差异。';
    const customIndex = initial.roles.length;
    await edit('add-role').click();
    await role(customIndex).click();
    assert.equal(await enabled(customIndex).isChecked(), false);
    assert.deepEqual(await modelOrder(), []);
    assert.equal(await editor.locator('[data-key="effort"]').count(), 0);
    await field('name').fill(newName);
    await field('what').fill(what);
    await edit('detail').click();
    await field('guide').fill(guide);
    assert.deepEqual(readDispatch(), initial, 'adding and editing only updates the draft');
    await save();

    const added = readDispatch().roles.find(role => role.name === newName);
    assert.ok(added, 'the new role is saved');
    const { id, name } = added;
    assert.deepEqual(ids(readDispatch().roles), [...initialIds, id]);
    assert.equal(added.what, what);
    assert.equal(added.guide, guide);
    assert.deepEqual(added.models, []);
    assert.equal(added.enabled, false);
    assert.deepEqual(ids(summary()), initialIds);

    await reload();
    await role(customIndex).click();
    assert.deepEqual(await modelOrder(), []);
    assert.equal(await enabled(customIndex).isChecked(), false);
    await enabled(customIndex).click();
    await role(0).click();
    await edit('save').click();
    assert.match(await editor.locator('.dp-status').innerText(), /轨迹校验员/);
    assert.equal(await field('name').inputValue(), newName);
    assert.ok(await edit('add').evaluate(el => document.activeElement === el));
    assert.equal(readDispatch().roles.at(-1).enabled, false, 'an empty role cannot be activated');
    await edit('add').click();
    assert.deepEqual(await modelOrder(), [['lead', 1]]);
    await candidate(0).locator('[data-edit="remove"]').click();
    assert.deepEqual(await modelOrder(), []);
    assert.equal(await enabled(customIndex).isChecked(), false);
    await edit('add').click();
    assert.deepEqual(await modelOrder(), [['lead', 1]], 'first candidate starts at priority 1');
    assert.equal(await enabled(customIndex).isChecked(), false, 'adding a candidate does not activate a role');
    await enabled(customIndex).click();
    await save();
    const activated = readDispatch().roles.at(-1);
    assert.equal(activated.enabled, true);
    assert.deepEqual(activated.models, [{tool: 'lead', priority: 1}]);
    assert.deepEqual(summary(), [
      ...initial.roles.map(({ id, name, what }) => ({ id, name, what })), { id, name, what }
    ]);
    assert.equal(rolesCli('--role', id).instructions, guide);

    await reload();
    await role(customIndex).click();
    assert.ok(await enabled(customIndex).isChecked());
    await field('name').fill(renamed);
    await enabled(customIndex).click();
    assert.equal(await enabled(customIndex).isChecked(), false);
    await save();
    assert.deepEqual(readDispatch().roles.find(role => role.id === id), { ...activated, name: renamed, enabled: false });
    assert.deepEqual(ids(summary()), initialIds, 'the CLI skips the disabled role');

    await reload();
    assert.deepEqual(await roleNames(), [...initialNames, renamed]);
    assert.equal(await enabled(customIndex).isChecked(), false);
    await role(customIndex).click();
    assert.equal(await field('name').inputValue(), renamed);
    assert.equal(await field('what').inputValue(), what);
    await edit('detail').click();
    assert.equal(await field('guide').inputValue(), guide);
    await edit('detail').click();
    await enabled(customIndex).click();
    assert.ok(await enabled(customIndex).isChecked());
    await save();
    assert.deepEqual(summary().at(-1), { id, name: renamed, what });

    await drag(page, roleRow(2).locator('[data-sort="role"]'), roleRow(1));
    const reorderedIds = ['lead', 'ordinary', 'planner', id];
    const reorderedNames = [initialNames[0], initialNames[2], initialNames[1], renamed];
    assert.deepEqual(await roleNames(), reorderedNames);
    await role(2).click();
    assert.deepEqual(await modelOrder(), [['lead', 2], ['codex', 5], ['claude', 5]]);
    await drag(page, candidate(0).locator('[data-sort="model"]'), candidate(2));
    const reorderedModels = [['codex', 2], ['claude', 5], ['lead', 5]];
    assert.deepEqual(await modelOrder(), reorderedModels);
    await save();
    assert.deepEqual(ids(summary()), reorderedIds);
    const originalModels = initial.roles[1].models;
    const reordered = readDispatch();
    assert.deepEqual(reordered.roles[2].models, [
      { ...originalModels[1], priority: 2 }, originalModels[2], { ...originalModels[0], priority: 5 }
    ]);
    await reload();
    assert.deepEqual(await roleNames(), reorderedNames);
    await role(2).click();
    assert.deepEqual(await modelOrder(), reorderedModels);

    const defaultNames = defaults.map(role => role.name);
    await confirm(page, edit('defaults'), false);
    assert.deepEqual(await roleNames(), reorderedNames);
    await confirm(page, edit('defaults'), true);
    assert.deepEqual(await roleNames(), defaultNames);
    assert.deepEqual(readDispatch(), reordered, 'restoring defaults updates the draft only');
    assert.deepEqual(ids(summary()), reorderedIds);
    await confirm(page, edit('reload'), false);
    assert.deepEqual(await roleNames(), defaultNames);
    await confirm(page, edit('reload'), true);
    await until(() => edit('reload').isEnabled(), 'discarded default role draft');
    assert.deepEqual(await roleNames(), reorderedNames);

    await role(customIndex).click();
    await confirm(page, edit('delete-role'), false);
    assert.deepEqual(await roleNames(), reorderedNames);
    await confirm(page, edit('delete-role'), true);
    assert.deepEqual(await roleNames(), reorderedNames.slice(0, -1));
    assert.deepEqual(readDispatch(), reordered, 'deletion updates the draft only');
    await save();
    assert.deepEqual(ids(readDispatch().roles), reorderedIds.slice(0, -1));
    assert.deepEqual(ids(summary()), reorderedIds.slice(0, -1));
    await reload();
    assert.deepEqual(await roleNames(), reorderedNames.slice(0, -1));

    await confirm(page, edit('defaults'), true);
    await save();
    const normalize = role => ({ enabled: true, pick: 'order', ...role });
    const restored = readDispatch();
    assert.deepEqual({ ...restored, roles: restored.roles.map(normalize) }, { ...initial, roles: defaults.map(normalize) });
    assert.deepEqual(ids(summary()), ['lead']);
    await reload();
    assert.deepEqual(await roleNames(), defaultNames);
    assert.ok(await enabled(0).isChecked());
    assert.deepEqual(await modelOrder(), [['lead', 1]]);
    for (let i = 1; i < defaults.length; i++) {
      await role(i).click();
      assert.equal(await enabled(i).isChecked(), false);
      assert.deepEqual(await modelOrder(), []);
    }
    const calls = path.join(home, 'calls');
    assert.ok(!fs.existsSync(calls) || fs.readdirSync(calls).length === 0, 'no tasks were dispatched');
    assert.deepEqual(errors, []);
    console.log('Desk role editor passed: add, rename, enable, sort, delete, restore and offline CLI');
  } finally {
    if (app) await app.close();
    if (path.dirname(scratch) === tempRoot && path.basename(scratch).startsWith('desk-role-editor-')) {
      fs.rmSync(scratch, { recursive: true, force: true, maxRetries: 4, retryDelay: 200 });
    }
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
