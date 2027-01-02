// Rebuild the canvas screenshots from synthetic records only, in a headless browser.
// Build Desk, then run node scripts/canvas-screenshots.cjs.
'use strict';
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const desktop = path.resolve(__dirname, '..'), output = path.resolve(desktop, '../docs/assets/personal');
const now = new Date(2026, 10, 1, 12, 5).getTime(), at = (hour, minute) => new Date(2026, 10, 1, hour, minute).toISOString();

// [id, owner, agent, model, state, start, end, Chinese title, English title]
const pages = [['首页', 'home page'], ['搜索页', 'search page'], ['商品页', 'product page'], ['购物车', 'cart'], ['结算页', 'checkout'], ['订单页', 'orders page'], ['帮助中心', 'help center'], ['设置页', 'settings page']];
const tasks = [
  ['feedback', 'main', 'claude-code', 'claude-opus-5-5', 'completed', at(8, 5), at(9, 2), '整理十月的用户反馈', 'Sort the user feedback from October'],
  ['classify', 'feedback', 'antigravity', 'gemini-4-neon', 'completed', at(8, 9), at(8, 45), '把 320 条反馈按主题归类', 'Group 320 comments by topic'],
  ['frequent', 'feedback', 'codex', 'gpt-6-terra', 'completed', at(8, 10), at(8, 37), '统计出现最多的问题', 'Count the most frequent problems'],
  ['compare', 'main', 'claude-code', 'claude-opus-5-5', 'running', at(9, 20), null, '给商品页加上对比功能', 'Add a comparison view to the product page'],
  ['table', 'compare', 'antigravity', 'gemini-4-neon', 'completed', at(9, 26), at(10, 5), '设计对比表格的样式', 'Design the comparison table'],
  ['api', 'compare', 'codex', 'gpt-6-terra', 'running', at(9, 27), null, '实现对比数据接口', 'Build the comparison API'],
  ['tests', 'compare', 'opencode', null, 'failed', at(9, 30), at(10, 40), '补齐接口测试', 'Complete the API tests'],
  ['tests2', 'compare', 'copilot', null, 'running', at(10, 41), null, '补齐接口测试', 'Complete the API tests'],
  ['saved', 'compare', 'claude-code', 'claude-sonnet-5-5', 'running', at(10, 2), null, '迁移旧的收藏数据', 'Migrate the saved items'],
  ['access', 'main', 'codex', 'gpt-6-terra', 'running', at(11, 35), null, '检查 8 个页面的无障碍问题', 'Check eight pages for accessibility problems'],
  ...pages.map(([zh, en], i) => ['page' + i, 'access', i % 2 ? 'claude-code' : 'antigravity', null, i < 5 ? 'completed' : 'running', at(11, 38 + i), i < 5 ? at(11, 52 + i) : null, '检查' + zh, 'Check the ' + en])
];

function frame(language) {
  const text = (zh, en) => language === 'en' ? en : zh;
  const data = { home: 'sample', exists: true, agents: {}, calls: {}, requests: {}, messages: {}, warnings: [], desk: { controller_id: 'main' } };
  for (const [id, owner, provider, model, state, created_at, finished_at, zh, en] of tasks) {
    const name = text(zh, en);
    data.agents[id] = { agent_id: id, call_id: id, owner_id: owner, name };
    data.calls[id] = { id, agent_id: id, state, directory: '', handle: { phase: 'execution', started_at: created_at },
      task: { call_id: id, agent_id: id, controller_id: owner, provider, model, prompt: name, workspace: text('D:\\code\\商店', 'D:\\code\\shop'), created_at },
      result: finished_at ? { outcome: state, content: '', finished_at } : null };
  }
  Object.assign(data.calls.tests, { handoff_to: 'tests2' }); data.calls.tests.result.error_code = 'quota_exhausted'; data.calls.tests2.task.handoff_from = 'tests';
  data.requests['saved/r1'] = { id: 'r1', call_id: 'saved', pending: true, delegate_to_parent: true, decision: null, resolution: null,
    request: { kind: 'approval_required', created_at: at(11, 58), title: text('写入数据库', 'Write to the database'), user_required: true, payload: {}, scopes: ['once'] } };
  data.messages.m1 = { id: 'm1', message: { from: 'table', to: 'api', content: text('表格每行需要单位字段。', 'Each row needs a unit.'), created_at: at(9, 58) }, delivery: { state: 'delivered' } };
  return { event: 'snapshot', demo: false, python: '', language, theme: 'light', data };
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    for (const language of ['zh', 'en']) {
      const page = await browser.newPage({ viewport: { width: 1440, height: 980 } }), errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.clock.setFixedTime(now);
      await page.addInitScript(frame => { window.desk = { platform: 'win32', initial: async () => frame, subscribe() {} }; }, frame(language));
      await page.goto(pathToFileURL(path.join(desktop, 'renderer/index.html')).href);
      await page.locator('.page-tab').nth(2).click();
      await page.locator('[data-canvas="links"]').click();
      await page.locator('path[data-talk]').waitFor({ state: 'attached' });
      await page.locator('[data-canvas="fit"]').click();
      await page.waitForTimeout(400);
      await page.evaluate(async () => { await document.fonts.ready; await Promise.all([...document.images].map(image => image.decode())); });
      await page.mouse.move(1, 1);
      await page.screenshot({ path: path.join(output, `canvas-${language}.png`), animations: 'disabled' });
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log('Canvas screenshots rebuilt.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
