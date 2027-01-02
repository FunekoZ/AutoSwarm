// The private assistant's canvas in a browser: the demo, then records pushed through a stand-in for Desk's
// bridge, so groups, live updates, dragging and saved positions run without Electron or a model.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path'), fs = require('node:fs');
const { pathToFileURL } = require('node:url');

const desktop = path.resolve(__dirname, '..'), output = path.resolve(desktop, '../.tmp-test/desk-ui');
fs.mkdirSync(output, { recursive: true });
const url = pathToFileURL(path.join(desktop, 'renderer/index.html')).href;
const now = Date.now(), ago = hours => new Date(now - hours * 3_600_000).toISOString();

/** Each row is [id, owner, hours since start, state]. */
function snapshot(rows) {
  const data = { home: 'D:\\records', exists: true, agents: {}, calls: {}, requests: {}, messages: {}, warnings: [], desk: { controller_id: 'main' } };
  for (const [id, owner, hours, state = 'completed', provider = 'codex'] of rows) {
    data.agents[id] = { agent_id: id, call_id: id, owner_id: owner, name: 'Task ' + id };
    data.calls[id] = { id, agent_id: id, state, directory: '', handle: { phase: 'execution', started_at: ago(hours) },
      task: { call_id: id, agent_id: id, controller_id: owner, provider, prompt: 'Prompt of ' + id, workspace: 'D:\\code', created_at: ago(hours) },
      result: state === 'completed' ? { outcome: state, content: 'Result of ' + id, finished_at: ago(hours - .1) } : null };
  }
  return { event: 'snapshot', demo: false, python: '', language: 'zh', theme: 'light', data };
}
const rows = [['lead', 'main', 5, 'running'], ...Array.from({ length: 7 }, (_, i) => [`kid${i}`, 'lead', 4 - i / 10]), ['solo', 'main', 2, 'running', 'claude-code'], ['helper', 'solo', 1, 'running'], ['older', 'main', 60]];

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const errors = [];
    const open = async (query, frame) => {
      const context = await browser.newContext({ viewport: { width: 1320, height: 900 } });
      if (frame) await context.addInitScript(frame => {
        window.desk = { platform: 'win32', initial: async () => window.nextFrame || frame, subscribe: receive => { window.push = receive; } };
      }, frame);
      const page = await context.newPage();
      page.setDefaultTimeout(8000);
      page.on('pageerror', error => errors.push(error.message));
      page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
      await page.goto(url + query);
      await page.waitForSelector('.page-tabs');
      return page;
    };
    const tabs = page => page.locator('.page-tab').allInnerTexts();
    const box = (page, id) => page.locator(`.canvas-card[data-task="${id}"]`).boundingBox();
    const near = (a, b, what) => assert.ok(Math.abs(a - b) <= 2, `${what}: ${a} is not ${b}`);
    const transform = page => page.locator('.canvas-stage').evaluate(el => getComputedStyle(el).transform);
    const settle = page => page.waitForTimeout(450);

    // The demo: a third tab on the assistant only, every conversation with its subtasks, and the handoff.
    const demo = await open('?lang=zh');
    assert.deepEqual(await tabs(demo), ['对话', '轨迹', '画布']);
    await demo.locator('.page-tab').nth(2).click();
    await demo.waitForSelector('.canvas-card');
    for (const id of ['call_01', 'call_02', 'call_07', 'call_08', 'call_09']) assert.equal(await demo.locator(`.canvas-card[data-task="${id}"]`).count(), 1, id);
    assert.equal(await demo.locator('.canvas-card[data-task="call_meta"]').count(), 0, 'the assistant is not one of its own tasks');
    assert.equal(await demo.locator('path[data-edge="call_02>call_07"]').count(), 1);
    assert.equal(await demo.locator('path[data-handoff="call_design>call_resume"]').count(), 1);
    assert.equal(await demo.locator('#assistant-form').count(), 0);
    const overlapping = () => demo.evaluate(() => {
      const shown = selector => [...document.querySelectorAll(selector)].map(el => el.getBoundingClientRect()).filter(box => box.width);
      const hit = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
      const days = shown('.canvas-ruler-day'), cards = shown('.canvas-card, .canvas-group');
      return [days.filter((a, i) => days.slice(i + 1).some(b => hit(a, b))).length, shown('.canvas-edge-pill rect').filter(pill => cards.some(card => hit(pill, card))).length];
    });
    for (const button of ['latest', 'fit']) {
      await demo.locator(`[data-canvas="${button}"]`).click(); await settle(demo);
      assert.deepEqual(await overlapping(), [0, 0], button + ': dates and handoff labels are readable');
    }
    await demo.screenshot({ path: path.join(output, 'canvas-demo.png') });
    await demo.locator('aside [data-session="call_01"]').click();
    assert.deepEqual(await tabs(demo), ['对话', '轨迹'], 'a conversation keeps its two tabs');
    await demo.locator('aside [data-action="overview"]').click();
    await demo.locator('.page-tab').first().click();
    assert.equal(await demo.locator('#assistant-form').count(), 1, 'the conversation is still there');

    const english = await open('?lang=en');
    await english.locator('.page-tab').nth(2).click();
    await english.locator('.canvas-card[data-task="call_02"]').click();
    const labels = await english.locator('.canvas-bar, .canvas-legend, .canvas-ruler, .canvas-details-actions, .canvas-details h3, .canvas-meta dt').allInnerTexts();
    assert.doesNotMatch(labels.join('\n'), /[\u4e00-\u9fff]/);

    // Nothing is called empty before the records are read.
    const fresh = await open('', { event: 'connecting', demo: false, python: '', language: 'zh', theme: 'light' });
    await fresh.locator('.page-tab').nth(2).click();
    assert.equal(await fresh.locator('.canvas-empty').isVisible(), false);
    await fresh.evaluate(frame => window.push(frame), snapshot([]));
    await fresh.waitForSelector('.canvas-empty');
    assert.equal(await fresh.locator('.canvas-legend').isVisible(), false);
    await fresh.evaluate(frame => window.push(frame), snapshot(rows));
    await fresh.waitForSelector('.canvas-card[data-task="solo"]');
    assert.equal(await fresh.locator('.canvas-empty').isVisible(), false);

    // Records: a group of subtasks opens into a frame and closes again.
    const page = await open('', snapshot(rows));
    await page.locator('.page-tab').nth(2).click();
    await page.waitForSelector('.canvas-card[data-task="solo"]');
    await settle(page);
    assert.equal(await page.locator('.canvas-card[data-task="older"]').count(), 0, 'older than a day');
    assert.equal(await page.locator('.canvas-card[data-task="kid0"]').count(), 0);
    await page.locator('.canvas-group[data-group="lead"]').click();
    await page.waitForSelector('.canvas-frame[data-group="lead"]');
    assert.equal(await page.locator('.canvas-card[data-task^="kid"]').count(), 7);
    await page.locator('.canvas-frame[data-group="lead"] [data-canvas="collapse"]').click();
    await page.waitForSelector('.canvas-group[data-group="lead"]');

    // Dragging moves the card and its lines, survives updates during the drag, and is there after a reload.
    await page.locator('[data-canvas="fit"]').click(); await settle(page);
    const edge = () => page.locator('path[data-edge="solo>helper"]').getAttribute('d');
    const before = await box(page, 'helper'), lead = await box(page, 'lead'), line = await edge();
    await page.mouse.move(before.x + 40, before.y + 40); await page.mouse.down();
    await page.mouse.move(before.x + 70, before.y + 80, { steps: 4 });
    await page.evaluate(frame => window.push(frame), snapshot([...rows, ['late', 'main', .1, 'running']]));
    await page.mouse.move(before.x + 100, before.y + 130, { steps: 4 });
    const held = await box(page, 'helper');
    near(held.x, before.x + 60, 'held x'); near(held.y, before.y + 90, 'held y');
    assert.notEqual(await edge(), line, 'the line follows the card');
    await page.mouse.up();
    await page.waitForSelector('.canvas-card[data-task="late"]');
    await settle(page);
    const dropped = await box(page, 'helper'), still = await box(page, 'lead');
    near(dropped.x, before.x + 60, 'dropped x'); near(dropped.y, before.y + 90, 'dropped y');
    near(still.x, lead.x, 'the view stays where it was');
    assert.equal(await page.locator('.canvas-details').isVisible().catch(() => false), false, 'a drag is not a click');
    const placed = () => page.evaluate(() => Object.keys(JSON.parse(localStorage.getItem('autoswarm-desk-canvas')).positions || {}));
    assert.deepEqual(await placed(), ['helper']);
    const offset = async () => { const a = await box(page, 'solo'), b = await box(page, 'helper'); return [(b.x - a.x) / a.width, (b.y - a.y) / a.height]; };
    const moved = await offset();
    await page.reload();
    await page.waitForSelector('.page-tabs');
    await page.locator('.page-tab').nth(2).click();
    await page.waitForSelector('.canvas-card[data-task="helper"]'); await settle(page);
    (await offset()).forEach((value, i) => assert.ok(Math.abs(value - moved[i]) < .02, 'the saved position is back'));
    await page.locator('[data-canvas="arrange"]').click(); await settle(page);
    assert.notDeepEqual((await offset()).map(value => value.toFixed(1)), moved.map(value => value.toFixed(1)));
    assert.deepEqual(await placed(), []);

    // Filters.
    await page.locator('select[data-canvas-hours]').selectOption('72');
    await page.waitForSelector('.canvas-card[data-task="older"]');
    await page.locator('[data-canvas-filter="live"]').click();
    await page.waitForSelector('.canvas-card[data-task="older"]', { state: 'detached' });
    assert.equal(await page.locator('.canvas-card[data-task="helper"]').count(), 1);
    await page.locator('[data-canvas-filter="all"]').click();

    // Zoom and details; opening a conversation and coming back keeps the view.
    const scale = () => page.locator('.canvas-stage').evaluate(el => new DOMMatrix(getComputedStyle(el).transform).a);
    const first = await scale();
    await page.locator('[data-canvas="zoom-out"]').click(); await settle(page);
    assert.ok(await scale() < first);
    await page.locator('[data-canvas="zoom-reset"]').click(); await settle(page);
    near(await scale() * 100, 100, 'actual size');
    await page.locator('[data-canvas="fit"]').click(); await settle(page);
    await page.locator('.canvas-card[data-task="helper"]').click();
    const details = page.locator('.canvas-details');
    assert.match(await details.innerText(), /Task helper[\s\S]*Prompt of helper/);
    await details.locator('[data-canvas-jump="solo"]').first().click(); await settle(page);
    assert.match(await details.innerText(), /Task solo/);
    const view = await transform(page);
    await details.locator('[data-session="solo"]').click();
    assert.match(await page.locator('h1').innerText(), /Task solo/);
    await page.locator('aside [data-action="overview"]').click();
    await page.waitForSelector('.canvas-card[data-task="solo"]');
    assert.equal(await transform(page), view, 'back to the same view');
    await page.screenshot({ path: path.join(output, 'canvas-records.png') });

    await page.setViewportSize({ width: 640, height: 720 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    assert.deepEqual(errors, []);
    console.log('PASS: assistant canvas in the demo and with records: groups, dragging during updates, saved positions, filters, zoom, details, narrow layout.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
