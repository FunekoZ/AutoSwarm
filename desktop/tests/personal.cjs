// Exercise the native IPC, configuration transaction and watcher without a live model.
const { _electron: electron } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path'), fs = require('node:fs'), os = require('node:os');
const { python, until } = require('./helpers.cjs');
const desktop = path.resolve(__dirname, '..');
const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'desk-personal-'));
const home = path.join(scratch, 'records'), config = path.join(home, 'config.json');
fs.mkdirSync(home);
const roles = ['lead','planner','deputy','secretary','frontend','hard','ordinary','mechanical'].map(id=>({
  id, name:id, what:'old', fallback:'lead', models:[{tool:'lead'}]
}));
const dispatch = {roles, tools:{codex:{enabled:false,billing:'plan'},agy:{enabled:false,billing:'plan'},claude:{enabled:true,billing:'metered'}},ask_first:'Ask'};
fs.writeFileSync(config,JSON.stringify({dispatch}));
const env = {...process.env, AUTOSWARM_DESK_MANAGE_SKILLS:'0', AUTOSWARM_DESK_LANGUAGE:'zh',
  AUTOSWARM_HOME:home, AUTOSWARM_DESK_PYTHON:python, AUTOSWARM_DESK_USER_DATA:path.join(scratch,'prefs'),
  HOME:scratch, USERPROFILE:scratch, CODEX_HOME:path.join(scratch,'.codex'), CLAUDE_CONFIG_DIR:path.join(scratch,'.claude')};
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
    await until(()=>page.evaluate(async()=> (await window.desk?.initial())?.assistantSettings?.ready),'local control');
    await click('[data-action="quota"]');
    await page.waitForSelector('.q-row:not(.q-head)');
    assert.equal(await page.locator('.q-name').count(),4);
    assert.equal(await page.locator('.q-usage tbody tr').count(),3);
    await click('[data-action="dispatch-settings"][data-pane="limits"]');
    await get('[data-pool="codex"][data-limit="stop_weekly"]').fill('4.5');
    await click('[data-pane="roles"]');
    assert.equal(await page.locator('[data-role]').count(),8);
    await click('[data-role="3"]');
    await get('[data-field="what"]').fill('需要持续跟进');
    await click('[data-pref="prefer_group_dispatch"]');
    await click('[data-edit="detail"]');
    await get('[data-field="guide"]').fill('秘书职责正文');
    await click('[data-edit="detail"]');
    await click('[data-edit="add"]');
    await page.locator('[data-key="tool"]').last().selectOption('codex');
    await get('[data-key="name"]').fill('astra');
    await page.locator('[data-key="effort"]').last().fill('high');
    await click('[data-pane="ask"]');
    await get('[data-field="ask_first"]').fill('请先确认。');
    await click('[data-edit="save"]');
    await until(async()=> (await get('.dp-status').innerText()).includes('已保存'),'saved');
    const disk=JSON.parse(fs.readFileSync(config,'utf8')).dispatch, secretary=disk.roles[3];
    assert.equal(disk.ask_first,'请先确认。');
    assert.equal(disk.limits.codex.stop_weekly,4.5);
    assert.equal(secretary.what,'需要持续跟进');
    assert.equal(secretary.guide,'秘书职责正文');
    assert.equal(secretary.coordination.prefer_group_dispatch,true);
    assert.deepEqual(secretary.models[1],{tool:'codex',family:'astra',effort:'high',priority:2});
    await click('[data-pane="preview"]');
    await click('[data-edit="preview"]');
    await page.waitForSelector('.dp-chosen');
    assert.match(await get('.dp-result').innerText(),/已停用/);
    assert.ok(!fs.existsSync(path.join(home,'calls')) || !fs.readdirSync(path.join(home,'calls')).length);
    await click('[data-edit="close"]');
    await click('aside [data-action="settings"]');
    await click('#settings [data-action="dispatch-settings"]');
    await click('[data-role="3"]');
    assert.equal(await get('[data-field="what"]').inputValue(),'需要持续跟进');
    await click('[data-edit="detail"]');
    assert.equal(await get('[data-field="guide"]').inputValue(),'秘书职责正文');
    await click('[data-edit="close"]');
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
    assert.ok(await page.evaluate(async()=>window.desk.dispatch('other','load').then(()=>false,()=>true)));
    assert.deepEqual(errors,[]);
    console.log('Desk dispatch checks passed: quota, editor, role preview, saved config, checkpoint and demo isolation');
  } finally {
    if(app) await app.close();
    if (path.dirname(scratch)===os.tmpdir() && path.basename(scratch).startsWith('desk-personal-')) {
      fs.rmSync(scratch,{recursive:true,force:true,maxRetries:4,retryDelay:200});
    }
  }
})().catch(err=>{console.error(err); process.exitCode=1;});
