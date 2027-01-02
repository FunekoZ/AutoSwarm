// Exercise the native IPC, configuration transaction and watcher without a live model.
const { _electron: electron } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path'), fs = require('node:fs'), os = require('node:os');
const { python, until } = require('./helpers.cjs');
const desktop = path.resolve(__dirname, '..');
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'desk-personal-'));
const home = path.join(scratch, 'records'), config = path.join(home, 'config.json');
const readConfig = () => JSON.parse(fs.readFileSync(config,'utf8'));
fs.mkdirSync(home);
const roles = ['lead','planner','deputy','secretary','frontend','hard','ordinary','mechanical'].map(id=>({
  id, name:id, what:'old', fallback:'lead', models:[{tool:'lead'}]
}));
const dispatch = {roles, tools:{codex:{enabled:false,billing:'plan'},agy:{enabled:false,billing:'plan'},claude:{enabled:true,billing:'metered'}},ask_first:'Ask'};
fs.writeFileSync(config,JSON.stringify({dispatch}));
const env = {...process.env, AUTOSWARM_DESK_MANAGE_SKILLS:'0', AUTOSWARM_DESK_LANGUAGE:'zh',
  AUTOSWARM_HOME:home, AUTOSWARM_DESK_PYTHON:python, AUTOSWARM_DESK_USER_DATA:path.join(scratch,'prefs'),
  HOME:scratch, USERPROFILE:scratch, CODEX_HOME:path.join(scratch,'.codex'), CLAUDE_CONFIG_DIR:path.join(scratch,'.claude'),
  GEMINI_HOME:path.join(scratch,'.gemini')};
delete env.ELECTRON_RUN_AS_NODE;
let app;
(async()=>{
  const errors=[];
  try {
    app=await electron.launch({args:[desktop],env});
    const page=await app.firstWindow();
    page.on('pageerror',e=>errors.push(e.message));
    page.setDefaultTimeout(12000);
    const get=s=>page.locator(s).first(), click=s=>get(s).click();
    const quota='aside [data-action="quota"]';
    const subagents=`${quota} + button[data-action="subagents"]`;
    const editor='main #dispatch-editor', limits='#quota-limits';
    await until(()=>page.evaluate(async()=> (await window.desk?.initial())?.assistantSettings?.ready),'local control');
    await page.waitForSelector(subagents);
    assert.equal(await page.locator(subagents).count(),1);
    assert.match(await get(subagents).textContent(),/子智能体配置/);
    await click(quota);
    await page.waitForSelector('.q-row:not(.q-head)');
    assert.equal(await get(quota).getAttribute('aria-current'),'page');
    assert.equal(await page.locator('.q-name').count(),4);
    const quotaLabels = await page.locator('.q-name b').allTextContents();
    assert.equal(quotaLabels[2], 'Antigravity · Claude');
    assert.equal(quotaLabels[3], 'Claude Code');
    assert.equal(await page.locator('.q-usage tbody tr').count(),3);
    assert.equal(await page.locator('details[data-key="quota-inactive-pools"]').count(),0);
    assert.equal(await page.locator('details[data-key="quota-inactive-usage"]').count(),0);
    assert.equal(await page.locator('#quota-installs').count(),1);
    const beforeLimits=readConfig();
    await click('main [data-action="quota-limits"]');
    await page.waitForSelector(`${limits} .dp-limit strong`);
    const limitLabels = await page.locator(`${limits} .dp-limit strong`).allTextContents();
    assert.deepEqual(limitLabels.slice(0, quotaLabels.length), quotaLabels);
    assert.equal(limitLabels.length, 15);
    assert.equal(await page.locator(`${limits} [data-pool="codex"][data-limit="stop_monthly"]`).count(), 0);
    const monthly = get(`${limits} [data-pool="opencode"][data-limit="stop_monthly"]`);
    assert.equal(await monthly.inputValue(), '1');
    assert.equal(await page.locator(`${limits} [data-pane], ${limits} [data-role]`).count(),0);
    const weekly = get(`${limits} [data-pool="codex"][data-limit="stop_weekly"]`);
    await weekly.fill('20');
    await monthly.fill('12');
    await click(`${limits} [data-edit="defaults"]`);
    assert.equal(await weekly.inputValue(), '1');
    assert.equal(await monthly.inputValue(), '1');
    assert.deepEqual(readConfig(), beforeLimits);
    const last = get(`${limits} [data-pool="jiuwen"][data-limit="stop_monthly"]`);
    await page.setViewportSize({width:940,height:580});
    await last.scrollIntoViewIfNeeded();
    await last.click();
    await last.fill('12.5');
    const box = await last.boundingBox(), footer = await get(limits+' .dp-foot').boundingBox();
    assert.ok(box.y+box.height <= footer.y+1, 'The last monthly limit stays above the save bar');
    await page.setViewportSize({width:1280,height:900});
    await weekly.fill('4.5');
    await click(`${limits} [data-edit="save"]`);
    await until(()=>readConfig().dispatch.limits?.codex?.stop_weekly===4.5,'quota limit saved');
    const afterLimits=readConfig();
    const previousLimits=beforeLimits.dispatch.limits;
    const expectedLimits={...previousLimits,codex:{...previousLimits?.codex,stop_weekly:4.5},jiuwen:{stop_monthly:12.5}};
    assert.deepEqual(afterLimits,{...beforeLimits,dispatch:{...beforeLimits.dispatch,limits:expectedLimits}});
    await click(`${limits} [data-edit="close"]`);
    await page.waitForSelector(limits,{state:'hidden'});
    await page.waitForSelector('.q-row:not(.q-head)');

    await click(subagents);
    await page.waitForSelector(`${editor} [data-role="3"]`);
    assert.equal(await get(subagents).getAttribute('aria-current'),'page');
    assert.equal(await get(editor).evaluate(el=>el.tagName==='DIALOG'),false);
    assert.equal(await page.locator(`${editor} [data-edit="close"], ${editor} [data-limit]`).count(),0);
    assert.deepEqual(await page.locator(`${editor} [data-pane]`).evaluateAll(nodes=>nodes.map(node=>node.dataset.pane)),['roles','ask','preview']);
    assert.equal(await page.locator('[data-role]').count(),8);
    const transfer = get('[data-field="transfer_mode"]');
    assert.equal(await transfer.inputValue(),'ask');
    assert.deepEqual(await transfer.locator('option').allTextContents(), ['自行决定','每次问我','不转移']);
    for (const mode of ['off','auto']) {
      await transfer.selectOption(mode);
      await click('[data-edit="save"]');
      await until(async()=> (await get('.dp-status').innerText()).includes('已保存'),'saved lead mode');
      assert.deepEqual(readConfig().dispatch.roles[0],{...afterLimits.dispatch.roles[0],transfer_mode:mode});
      await click('[data-edit="reload"]');
      await page.waitForSelector('[data-edit="reload"]:enabled');
      assert.equal(await transfer.inputValue(),mode);
    }
    await transfer.selectOption('ask');
    await click('[data-edit="save"]');
    await until(async()=> (await get('.dp-status').innerText()).includes('已保存'),'restored lead mode');
    assert.deepEqual(readConfig(),afterLimits);
    await click('[data-role="3"]');
    assert.equal(await page.locator('[data-field="transfer_mode"]').count(),0);
    const name = get('[data-field="name"]');
    await name.fill('PLANNER');
    assert.equal(await name.evaluate(el=>el.checkValidity()),false, 'duplicate role name');
    await name.fill('secretary');
    await get('[data-field="what"]').fill('需要持续跟进');
    assert.equal(await get('[data-key="tool"] option:checked').innerText(),'与主智能体相同');
    assert.equal(await page.locator('[data-pref], .dp-prefs').count(),0);
    assert.ok((await get(editor).innerText()).includes('数字越小优先级越高，优先级相同时按周额度富余派发。'));
    await click('[data-edit="detail"]');
    await get('[data-field="guide"]').fill('任务协调职责正文');
    await click('[data-edit="detail"]');
    await click('[data-edit="add"]');
    await page.locator('[data-edit="remove"]').last().click();
    assert.equal(await page.locator('.dp-model').count(),1);
    await click('[data-edit="add"]');
    const provider = page.locator('[data-key="tool"]').last();
    await provider.selectOption('cursor');
    assert.equal(await get('[data-key="kind"]').inputValue(), 'model');
    assert.equal(await page.locator('[data-key="effort"]').last().isDisabled(), true);
    await provider.selectOption('jiuwen');
    assert.equal(await get('[data-key="kind"]').inputValue(), 'model');
    assert.equal(await page.locator('[data-key="effort"]').last().isDisabled(), true);
    await provider.selectOption('muse');
    assert.equal(await get('[data-key="kind"]').isDisabled(), false);
    assert.equal(await page.locator('[data-key="effort"]').last().isDisabled(), false);
    for (const [tool, family, placeholder] of [['agy','系列最新版','输入系列名'],['claude','系列别名','输入别名'],['codex','系列最新版','输入系列名']]) {
      await provider.selectOption(tool);
      const kind = get('[data-key="kind"]');
      assert.deepEqual(await kind.locator('option').allTextContents(), [family,'指定型号']);
      assert.equal(await kind.inputValue(),'family');
      assert.equal(await get('[data-key="name"]').getAttribute('placeholder'),placeholder);
      await kind.selectOption('model');
      assert.equal(await get('[data-key="name"]').getAttribute('placeholder'),'输入完整型号');
      await kind.selectOption('family');
    }
    await get('[data-key="name"]').fill('fixture-family');
    await page.locator('[data-key="effort"]').last().fill('high');
    await click('[data-pane="ask"]');
    await click('[data-edit="defaults"]');
    assert.equal(await get('[data-field="ask_first"]').inputValue(),require('../../docs/examples/dispatch.json').ask_first);
    assert.deepEqual(readConfig(),afterLimits);
    await get('[data-field="ask_first"]').fill('请先确认。');
    await click('[data-edit="save"]');
    await until(async()=> (await get('.dp-status').innerText()).includes('已保存'),'saved');
    const disk=readConfig().dispatch, secretary=disk.roles[3];
    assert.equal(disk.ask_first,'请先确认。');
    assert.deepEqual(disk.limits,afterLimits.dispatch.limits);
    assert.equal(secretary.what,'需要持续跟进');
    assert.equal(secretary.guide,'任务协调职责正文');
    assert.equal(Object.hasOwn(secretary,'coordination'),false);
    assert.deepEqual(secretary.models[1],{tool:'codex',family:'fixture-family',effort:'high',priority:2});
    await click('[data-pane="preview"]');
    await click('[data-edit="preview"]');
    await page.waitForSelector('.dp-chosen');
    assert.match(await get('.dp-result').innerText(),/已停用/);
    assert.ok(!fs.existsSync(path.join(home,'calls')) || !fs.readdirSync(path.join(home,'calls')).length);

    await click(quota);
    await page.waitForSelector(editor,{state:'hidden'});
    await page.waitForSelector('.q-row:not(.q-head)');
    const changed=readConfig();
    changed.dispatch.roles[3].what='另一窗口更新的职责';
    fs.writeFileSync(config+'.update',JSON.stringify(changed));
    fs.renameSync(config+'.update',config);
    await click(subagents);
    await click(`${editor} [data-pane="roles"]`);
    await click('[data-role="3"]');
    assert.equal(await get('[data-field="what"]').inputValue(),'另一窗口更新的职责');
    await click('[data-edit="detail"]');
    assert.equal(await get('[data-field="guide"]').inputValue(),'任务协调职责正文');
    await get('[data-field="guide"]').fill('不应写入磁盘的草稿');
    for (const leave of [false,true]) {
      const confirm=page.waitForEvent('dialog').then(async dialog=>{
        assert.equal(dialog.type(),'confirm');
        assert.match(dialog.message(),/放弃尚未保存的修改/);
        if(leave) await dialog.accept(); else await dialog.dismiss();
      });
      await Promise.all([confirm,click(quota)]);
      if (!leave) assert.equal(await get(`${editor} [data-field="guide"]`).inputValue(),'不应写入磁盘的草稿');
    }
    await page.waitForSelector(editor,{state:'hidden'});
    await page.waitForSelector('.q-row:not(.q-head)');
    assert.deepEqual(readConfig(),changed);

    await click('aside [data-action="settings"]');
    await page.waitForSelector('#settings[open]');
    assert.equal(await page.locator('#settings [data-action="dispatch-settings"], #settings [data-action="subagents"], #settings [data-action="quota-limits"]').count(),0);
    await click('#settings [data-action="demo"]');
    await click('aside [data-session="call_08"]');
    if(await get('.dock-heading').getAttribute('aria-expanded')==='false') await click('.dock-heading');
    await click('[data-worker="call_resume"]');
    assert.equal(await page.locator('[data-worker="call_design"]').count(),0);
    assert.match(await get('[data-worker="call_resume"]').innerText(),/Codex → Antigravity/);
    assert.match(await get('.q-link').innerText(),/landing.css/);
    assert.equal(await page.locator('.q-link').count(),1);
    await click('.q-link [data-detail="call_design"]');
    await page.waitForSelector('.worker-scroll .q-link');
    assert.equal(await page.locator('aside [data-action="subagents"]').count(),0);
    assert.ok(await page.evaluate(async home=>window.desk.dispatch(home,'load').then(()=>false,()=>true),home));
    assert.deepEqual(readConfig(),changed);
    assert.deepEqual(errors,[]);
    console.log('Desk dispatch checks passed: quota, editor, role preview, saved config, checkpoint and demo isolation');
  } finally {
    if(app) await app.close();
    if (path.dirname(scratch)===os.tmpdir() && path.basename(scratch).startsWith('desk-personal-')) {
      fs.rmSync(scratch,{recursive:true,force:true,maxRetries:4,retryDelay:200});
    }
  }
})().catch(err=>{console.error(err); process.exitCode=1;});
