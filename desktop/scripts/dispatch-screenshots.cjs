// Rebuild the dispatch screenshots from the public defaults and synthetic readings only.
// Set AUTOSWARM_DESK_PYTHON, build Desk, then run node scripts/dispatch-screenshots.cjs.
'use strict';
const { _electron: electron } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const { execFileSync } = require('node:child_process');
const { python, until } = require('../tests/helpers.cjs');
const desktop = path.resolve(__dirname, '..');
const output = path.resolve(desktop, '../docs/assets/personal');
const interpreter = JSON.parse(execFileSync(python, ['-I', '-c', 'import json, sys; print(json.dumps(sys.executable))'],
  {encoding: 'utf8', windowsHide: true}));

function example(language) {
  const policy = structuredClone(require('../../docs/examples/dispatch.json'));
  const [lead, routine] = policy.roles;
  if (language === 'en') {
    policy.roles.forEach((role,i) => role.name = ['Lead','Routine tasks','Frontend & docs','Mechanical tasks'][i]);
    lead.what = 'Coordinate the assignment and handle small tasks directly.';
    routine.what = 'Use for investigation, implementation, fixes or tests that need judgment and fit no specialist role.';
  }
  return policy;
}

function sample(report) {
  const now = new Date(2026,10,1,17,16).getTime()/1000;
  const win = (left, hours, length) => ({left, reset:now+hours*3600, percent_per_hour:length?(100-left)/(length-hours):null});
  const readings = {
    codex:[win(62,2,5),win(73,106,168)], gemini:[win(81,4,5),win(48,76,168)],
    '3p':[null,win(0,18,168)], opencode:[win(51,2,5),win(35,47,168),win(68,414)],
    copilot:[null,null,win(42,318)]
  };
  const values = {
    codex:[45022,56007,34404,74000,80502,55000,61000], agy:[29004,53432,42322,36002,76070,19602,27130],
    claude:[13001,19062,null,24000,7106,8000,19007], opencode:[9300,16009,5045,12000,14100,null,9240],
    copilot:[11001,9250,15400,7822,9070,13050,8070]
  };
  report.checked_at = now;
  for (const pool of report.pools) {
    if (pool.id==='claude') Object.assign(pool,{enabled:true,billing:'metered',status:'metered'});
    if (!readings[pool.id]) continue;
    const [five_hour,weekly,monthly] = readings[pool.id];
    Object.assign(pool,{enabled:true,billing:'plan',status:pool.id==='3p'?'below_limit':'available',five_hour,weekly,monthly});
  }
  for (const row of report.usage) {
    assert.equal(row.total_tokens, null, 'Expected an empty profile');
    const counts = values[row.tool] || [];
    row.daily = row.daily.map((_, i) => ({date:new Date(Date.UTC(2026,9,26+i)).toISOString().slice(0,10),tokens:counts[i]??null}));
    if (!counts.length) continue;
    const finished = counts.slice(0,6).filter(x=>x!==null);
    row.total_tokens = counts.reduce((a,b)=>a+b,0);
    row.tokens_per_day = finished.reduce((a,b)=>a+b,0)/finished.length;
    row.status = 'available';
  }
  return report;
}

// The rows shown have their Windows commands whatever system this runs on; versions and output are examples.
function sampleInstall(installers) {
  const shown = {
    copilot: {command:'winget install --id GitHub.Copilot --exact --accept-package-agreements --accept-source-agreements --disable-interactivity'},
    dsh: {command:'npm install -g @deepseek-ai/dsh@latest', needs:'Node.js 24+'},
    grok: {command:'irm https://x.ai/cli/install.ps1 | iex'}, kimi: {command:'irm https://code.kimi.com/kimi-code/install.ps1 | iex'},
    nanobot: {command:'uv tool install nanobot-ai'}
  };
  for (const [id, value] of Object.entries(shown)) Object.assign(installers[id], {needs:''}, value);
  const states = {
    grok: {
      state: 'running',
      output: 'Downloading Grok Build CLI...\nVerifying SHA-256 checksum... OK\nExtracting binaries...\nUpdating user PATH...',
      message: ''
    },
    hermes: { state: 'installed', output: 'Installed hermes 0.4.0\n', message: '' }
  };
  const versions = {
    'claude-code': '2.1.0', codex: '0.118.0', cursor: '2026.10.0', opencode: '1.3.0',
    hermes: '0.4.0', muse: '0.8.0', codebuddy: '1.4.0', antigravity: '1.12.0', jiuwen: '0.3.0'
  };
  const available = Object.fromEntries(Object.keys(installers).map(id => [
    id,
    Object.hasOwn(versions, id) ? { available: true, version: versions[id] } : { available: false, version: '' }
  ]));
  return { payload: { installers, states }, available };
}

async function render(language) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'autoswarm-readme-'));
  const prefs = path.join(scratch,'prefs'), home = path.join(scratch,'records');
  fs.mkdirSync(prefs); fs.mkdirSync(home);
  fs.writeFileSync(path.join(prefs,'preferences.json'), JSON.stringify({theme:'light',language}));
  fs.writeFileSync(path.join(home,'config.json'), JSON.stringify({dispatch:example(language)}));
  const env = {
    ...Object.fromEntries(Object.entries(process.env).filter(([name]) =>
      /^(SYSTEMROOT|WINDIR|COMSPEC|PATHEXT|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|XDG_RUNTIME_DIR|DBUS_SESSION_BUS_ADDRESS)$/i.test(name))),
    AUTOSWARM_HOME:home, AUTOSWARM_DESK_USER_DATA:prefs, AUTOSWARM_DESK_MANAGE_SKILLS:'0',
    AUTOSWARM_DESK_UPDATES:'off', AUTOSWARM_DESK_KEEP_ENV:'1', AUTOSWARM_DESK_LANGUAGE:language,
    AUTOSWARM_DESK_PYTHON:interpreter, HOME:scratch, USERPROFILE:scratch, APPDATA:scratch, LOCALAPPDATA:scratch,
    PATH:scratch, TMP:scratch, TEMP:scratch, TMPDIR:scratch, PYTHONNOUSERSITE:'1', PYTHONUTF8:'1'
  };
  const query = action => JSON.parse(execFileSync(interpreter, ['-m','autoswarm','desk',action],
    {env:{...env,PYTHONPATH:path.resolve(desktop,'../src')},cwd:scratch,windowsHide:true,encoding:'utf8'})).data;
  const scene = {quota:sample(query('quota')), load:query('dispatch'), install:sampleInstall(query('install'))};
  let app;
  try {
    app = await electron.launch({args:[desktop],cwd:scratch,env});
    const page = await app.firstWindow(), win = await app.browserWindow(page);
    const errors=[];
    page.on('pageerror', e=>errors.push(e.message));
    await until(()=>page.evaluate(async()=> {
      const init = await window.desk?.initial();
      return Boolean(init?.assistantSettings?.ready && init?.available);
    }),'local control');
    await win.evaluate((win, scene)=>{
      win.webContents.ipc.handle('desk:dispatch', async (_,home,action)=>{
        if (!Object.hasOwn(scene,action)) throw Error('Unexpected action '+action);
        return scene[action];
      });
      win.webContents.ipc.handle('desk:installers', async ()=> scene.install.payload);
      win.webContents.ipc.handle('desk:install', async ()=> {});
    }, scene);
    const shot = async (key,target=page) => {
      await page.evaluate(async()=>{await document.fonts.ready; await Promise.all([...document.images].map(i=>i.decode()));});
      await page.mouse.move(1,1);
      await target.screenshot({path:path.join(output,key+'-'+language+'.png'), animations:'disabled'});
    };
    const widths = async selector => {
      for (const width of [680,800,960,1100,1440]) {
        await page.setViewportSize({width,height:976});
        // Crossing the sidebar breakpoint replaces the DOM on resize.
        // Read the current, visible element, never a detached zero-sized one.
        const extra = await page.evaluate(async selector => {
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          const el = document.querySelector(selector);
          if (!el?.clientWidth) throw Error('Missing layout for '+selector);
          return el.scrollWidth - el.clientWidth;
        },selector);
        assert.ok(extra<=1, selector+' overflows by '+extra+' at '+width);
      }
    };
    await page.locator('aside [data-action="subagents"]').click();
    await page.locator('[data-role="1"]').waitFor();
    const checkboxStates = () => page.locator('[data-enabled]').evaluateAll(fields => fields.map(x=>x.checked));
    assert.deepEqual(await checkboxStates(),[true,false,false,false]);
    assert.deepEqual(await page.locator('.dp-model [data-key="tool"]').evaluateAll(fields=>fields.map(x=>x.value)),['lead']);
    await widths('#dispatch-editor .dp-scroll');
    await page.setViewportSize({width:1280,height:808});
    await shot('lead-transfer');
    await page.locator('[data-role="1"]').click();
    assert.equal(await page.locator('.dp-model').count(),0);
    await widths('#dispatch-editor .dp-scroll');
    await page.setViewportSize({width:1280,height:704});
    await shot('roles');
    const baseFrame = await page.evaluate(()=>window.desk.initial());
    await win.evaluate((win, frame)=>win.webContents.send('desk:frame', frame), {...baseFrame, available:scene.install.available});
    await page.locator('aside [data-action="quota"]').click();
    await page.locator('.q-grid.has-monthly').waitFor();
    await page.locator('[data-install="grok"][data-state="running"] .install-output').waitFor();
    await page.locator('[data-install="hermes"][data-state="installed"]').waitFor();
    await page.locator('[data-platform="cursor"].is-compact').waitFor();
    assert.equal(await page.locator('details[data-key="quota-inactive-pools"], details[data-key="quota-inactive-usage"]').count(), 0);
    await widths('.quota-scroll');
    await page.setViewportSize({width:1440,height:976});
    await page.locator('.conversation-scroll').evaluate(el=>{ el.scrollTop = 0; });
    const height = await page.evaluate(()=>Math.ceil(document.querySelector('.q-usage').getBoundingClientRect().bottom)+22);
    assert.ok(height > 976, 'Expected the full quota and usage tables');
    await page.setViewportSize({width:1440,height});
    await page.locator('.conversation-scroll').evaluate(el=>{ el.scrollTop = 0; });
    await shot('quota');
    await page.locator('main [data-action="quota-limits"]').click();
    await page.locator('#quota-limits [data-pool="opencode"]').first().waitFor();
    await widths('#quota-limits .dp-scroll');
    await page.setViewportSize({width:1440,height:1180});
    await shot('limits',page.locator('#quota-limits'));
    await page.locator('#quota-limits [data-edit="close"]').click();
    await page.locator('#quota-limits').waitFor({state:'hidden'});
    await page.setViewportSize({width:1280,height:960});
    await page.locator('.conversation-scroll').evaluate(el=>{ el.scrollTop = 0; });
    const fullHeight = await page.evaluate(()=>Math.ceil(document.querySelector('.q-page').getBoundingClientRect().bottom)+48);
    await page.setViewportSize({width:1280,height:fullHeight});
    await page.locator('.conversation-scroll').evaluate(el=>{ el.scrollTop = 0; });
    await shot('install', page.locator('#quota-installs'));
    assert.deepEqual(errors,[]);
    console.log(language+' screenshots and five widths passed');
  } finally {
    await app?.close();
    fs.rmSync(scratch,{recursive:true,force:true,maxRetries:5});
  }
}

(async()=>{for(const language of ['zh','en']) await render(language);})().catch(error=>{console.error(error);process.exitCode=1;});
