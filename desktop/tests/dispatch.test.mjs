import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import agents from '../renderer/agents.json' with { type: 'json' };
import EN from '../renderer/locale-en.json' with { type: 'json' };
import { setLanguage, t } from '../renderer/i18n.mjs';
import { tools, pools, reason, quotaPage, recheck, withLocal, withTool } from '../renderer/funekoz.mjs';
import { installSection } from '../renderer/install.mjs';
import { choices } from '../renderer/dispatch-picker.mjs';
import { effortDisabled, applyModelField, resetLimitsDefaults, models, limitsPane, previewPane,
  nextPriority, removeCandidate, findEnabledWithoutModels } from '../renderer/dispatch-editor.mjs';

const desktopDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EXPECTED_TOOLS = ['codex', 'agy', 'claude', 'opencode', 'cursor', 'copilot', 'muse', 'codebuddy', 'hermes', 'nanobot', 'dsh', 'grok', 'kimi', 'jiuwen'];
const EXPECTED_POOLS = ['codex', 'gemini', '3p', 'claude', 'opencode', 'cursor', 'copilot', 'muse', 'codebuddy', 'hermes', 'nanobot', 'dsh', 'grok', 'kimi', 'jiuwen'];
const NEW_TOOLS = EXPECTED_TOOLS.slice(3);

function allToolsSettings() {
  return Object.fromEntries(EXPECTED_TOOLS.map(key => [key, { enabled: false, billing: 'metered', models_off: [] }]));
}

function makeDays(values = []) {
  return Array.from({ length: 7 }, (_, i) => ({ date: `2027-01-0${i + 1}`, tokens: values[i] ?? null }));
}

function makePool(id, tool, overrides = {}) {
  return {
    id, tool, billing: null, enabled: false, status: 'unconfigured', source: 'unsupported', stale: false, error: '',
    limits: { stop_5h: 1, stop_weekly: 1, ...(NEW_TOOLS.includes(tool) ? { stop_monthly: 1 } : {}) },
    five_hour: null, weekly: null, ...(NEW_TOOLS.includes(tool) ? { monthly: null } : {}),
    ...overrides
  };
}

function makeUsage(tool, overrides = {}) {
  return {
    tool, source: 'none', status: 'no_data', daily: makeDays(), total_tokens: null, rate_days: 0, tokens_per_day: null,
    ...overrides
  };
}

test('all 14 dispatch tools and 15 pools reuse original platform names, logos and agy order', () => {
  assert.deepEqual(Object.keys(tools), EXPECTED_TOOLS);
  assert.deepEqual(Object.keys(pools), EXPECTED_POOLS);
  assert.equal(tools.codex, 'Codex');
  assert.equal(tools.agy, 'Antigravity');
  assert.equal(tools.claude, 'Claude Code');
  assert.equal(tools.dsh, 'DeepSeek Harness');
  assert.equal(tools.jiuwen, 'JiuwenSwarm');
  assert.equal(pools.gemini, 'Antigravity · Gemini');
  assert.equal(pools['3p'], 'Antigravity · Claude');
  for (const key of EXPECTED_TOOLS) {
    const provider = ({ claude: 'claude-code', agy: 'antigravity' })[key] || key;
    assert.equal(tools[key], agents.names[provider]);
    const ext = agents.pngLogos.includes(provider) ? 'png' : 'svg';
    assert.ok(fs.existsSync(path.join(desktopDir, 'assets', 'agents', `${provider}.${ext}`)), `logo exists for ${key}`);
  }
});

test('main.cjs desk:dispatch models whitelist accepts all 14 tools and rejects provider aliases or unknowns', () => {
  const source = fs.readFileSync(path.join(desktopDir, 'electron', 'main.cjs'), 'utf8');
  assert.match(source, /const DISPATCH_TOOLS\s*=\s*new Set\(/);
  assert.match(source, /action === 'models' && DISPATCH_TOOLS\.has\(value\)/);
  const derived = new Set(Object.keys(agents.names).map(id => ({ 'claude-code': 'claude', antigravity: 'agy' })[id] || id));
  assert.equal(derived.size, 14);
  for (const tool of EXPECTED_TOOLS) assert.ok(derived.has(tool), `whitelisted: ${tool}`);
  assert.equal(derived.has('claude-code'), false);
  assert.equal(derived.has('antigravity'), false);
  assert.equal(derived.has('unknown'), false);
});

test('empty worker lists stay disabled and adding the first candidate starts at priority one', () => {
  const lead = {id:'lead', models:[{tool:'lead', priority:1}]};
  const worker = {id:'ordinary', enabled:false, models:[]};
  const roles = [lead,worker];
  assert.equal(removeCandidate(lead, 0), false);
  assert.equal(findEnabledWithoutModels(roles), -1);
  assert.equal(nextPriority(worker), 1);
  for (const language of ['zh','en']) {
    setLanguage(language);
    const html = models(worker, {tools:allToolsSettings()});
    assert.doesNotMatch(html,/data-key="tool"/);
    assert.match(html,/data-edit="add"/);
  }
  worker.enabled = true;
  assert.equal(findEnabledWithoutModels(roles), 1);
  worker.models.push({tool:'lead', priority:nextPriority(worker)});
  assert.equal(nextPriority(worker), 2);
  assert.equal(findEnabledWithoutModels(roles), -1);
  assert.equal(removeCandidate(worker,0), true);
  assert.equal(worker.enabled,false);
  assert.deepEqual(worker.models,[]);
  assert.equal(nextPriority(worker),1);
});

test('editor switches new tools to exact model ID, clears leftover effort, disables Cursor/Jiuwen effort and supports the Muse catalog', () => {
  setLanguage('zh');
  for (const tool of NEW_TOOLS) {
    const row = { tool: 'codex', family: 'astra', effort: 'xhigh', priority: 1 };
    applyModelField(row, 'tool', tool);
    assert.equal(row.tool, tool);
    assert.equal(row.model, '', `${tool} defaults to model ID`);
    assert.equal(Object.hasOwn(row, 'family'), false);
    assert.equal(Object.hasOwn(row, 'effort'), false, `${tool} clears leftover effort`);
  }

  for (const [tool, expectedEffort] of [['codex', undefined], ['claude', undefined], ['agy', 'high']]) {
    const row = { tool: 'opencode', model: 'openai/gpt-5', effort: 'medium', priority: 1 };
    applyModelField(row, 'tool', tool);
    assert.equal(row.family, '', `${tool} keeps family default`);
    assert.equal(Object.hasOwn(row, 'model'), false);
    assert.equal(row.effort, expectedEffort);
  }

  // Switching away from agy cleans agy's auto effort; switching to cursor/jiuwen leaves no effort.
  const cursorRow = { tool: 'agy', family: 'neon', effort: 'xhigh', priority: 1 };
  applyModelField(cursorRow, 'tool', 'cursor');
  assert.deepEqual(cursorRow, { tool: 'cursor', model: '', priority: 1 });
  assert.equal(effortDisabled('cursor', 'model'), true);
  assert.equal(effortDisabled('cursor', 'family'), true);
  assert.equal(effortDisabled('jiuwen', 'model'), true);
  assert.equal(effortDisabled('jiuwen', 'family'), true);
  assert.equal(effortDisabled('agy', 'model'), true);
  assert.equal(effortDisabled('agy', 'family'), false);

  // Editing a loaded broken row with stale effort on cursor/jiuwen clears the disabled effort.
  const broken = { tool: 'jiuwen', model: 'old', effort: 'high', priority: 1 };
  applyModelField(broken, 'name', 'deepseek-v3');
  assert.deepEqual(broken, { tool: 'jiuwen', model: 'deepseek-v3', priority: 1 });

  // Switching kind on catalog-backed new tools preserves manual model and effort.
  const openCodeRow = { tool: 'opencode', model: 'volcengine/ark-code-latest', effort: 'high', priority: 1 };
  applyModelField(openCodeRow, 'kind', 'family');
  assert.deepEqual(openCodeRow, { tool: 'opencode', family: 'volcengine/ark-code-latest', effort: 'high', priority: 1 });

  // Muse MSP supports model discovery. Older builds still allow manual entry.
  const museRow = { tool: 'muse', model: 'muse-custom', priority: 1 };
  applyModelField(museRow, 'kind', 'family');
  assert.deepEqual(museRow, { tool: 'muse', family: 'muse-custom', priority: 1 });
  applyModelField(museRow, 'effort', 'high');
  assert.equal(museRow.effort, 'high');
  applyModelField(museRow, 'effort', '   ');
  assert.equal(Object.hasOwn(museRow, 'effort'), false);

  const settings = { tools: allToolsSettings() };
  const role = {
    id: 'ordinary', name: '常规任务', fallback: 'lead',
    models: [
      { tool: 'cursor', model: 'grok-4.7-high', priority: 1 },
      { tool: 'jiuwen', model: 'deepseek-v3', priority: 2 },
      { tool: 'muse', model: 'custom-muse', effort: 'high', priority: 3 },
      { tool: 'opencode', model: 'volcengine/ark-code-latest', effort: 'medium', priority: 4 }
    ]
  };
  const html = models(role, settings);
  for (const name of Object.values(tools)) assert.ok(html.includes(name), `tool option includes ${name}`);
  const rows = html.split('<div class="dp-model"').slice(1);
  // Cursor: combobox for model, disabled effort with "由型号决定", family option available.
  assert.match(rows[0], /data-key="name" role="combobox"/);
  assert.match(rows[0], /data-key="effort"[^>]*placeholder="由型号决定"[^>]*disabled/);
  assert.match(rows[0], /<option value="family" >系列最新版<\/option>/);
  // Jiuwen: combobox for model, disabled effort with "无强度".
  assert.match(rows[1], /data-key="name" role="combobox"/);
  assert.match(rows[1], /data-key="effort"[^>]*placeholder="无强度"[^>]*disabled/);
  assert.match(rows[2], /data-key="name" role="combobox"[^>]*value="custom-muse"/);
  assert.match(rows[2], /data-key="effort" role="combobox"[^>]*value="high"/);
  // OpenCode: combobox for both model and effort, family option available.
  assert.match(rows[3], /data-key="name" role="combobox"/);
  assert.match(rows[3], /data-key="effort" role="combobox"/);
  assert.match(rows[3], /<option value="family" >系列最新版<\/option>/);
});

test('picker supports native id/label/efforts and global efforts, never fabricates effort levels, and handles Cursor/Jiuwen', () => {
  // Empty catalog (no models, no efforts) never invents effort choices.
  assert.deepEqual(choices({ models: [] }, 'opencode', 'model', 'effort', 'custom-model', ''), []);
  assert.deepEqual(choices({ models: [] }, 'muse', 'model', 'effort', 'custom-model', ''), []);
  assert.deepEqual(choices({ models: [] }, 'lead', undefined, 'effort', '', ''), []);
  assert.deepEqual(choices({ models: [{ id: 'gpt-6-sol' }] }, 'codex', 'model', 'effort', 'gpt-6-sol', ''), []);

  // Per-model efforts win; models without per-model efforts fall back to global catalog.efforts.
  const opencodeCatalog = {
    models: [
      { id: 'volcengine/ark-code-latest', label: 'Ark Code', efforts: ['low', 'high'] },
      { id: 'deepseek/deepseek-v4-pro', label: 'DeepSeek V4 Pro', efforts: [] }
    ],
    efforts: ['low', 'medium', 'high']
  };
  assert.deepEqual(
    choices(opencodeCatalog, 'opencode', 'model', 'effort', 'volcengine/ark-code-latest', ''),
    [{ value: 'low' }, { value: 'high' }]
  );
  assert.deepEqual(
    choices(opencodeCatalog, 'opencode', 'model', 'effort', 'deepseek/deepseek-v4-pro', ''),
    [{ value: 'low' }, { value: 'medium' }, { value: 'high' }]
  );
  assert.deepEqual(
    choices(opencodeCatalog, 'opencode', 'model', 'effort', 'manual/custom-model', ''),
    [{ value: 'low' }, { value: 'medium' }, { value: 'high' }]
  );
  const nameChoices = choices(opencodeCatalog, 'opencode', 'model', 'name', '', 'ultra');
  assert.deepEqual(nameChoices.map(c => [c.value, c.hint, c.sameEffort]), [
    ['volcengine/ark-code-latest', 'Ark Code', false],
    ['deepseek/deepseek-v4-pro', 'DeepSeek V4 Pro', false]
  ]);
  const familyChoices = choices(opencodeCatalog, 'opencode', 'family', 'name', '', '');
  assert.deepEqual(familyChoices.map(c => c.value), ['ark-code-latest', 'deepseek-v4-pro']);

  // Cursor flattened IDs: never collapse grok-4.7-high to bare "high"; never return effort choices.
  const cursorCatalog = {
    models: [
      { id: 'grok-4.7-high', label: 'Grok 4.7 High' },
      { id: 'grok-4.7-xhigh', label: 'Grok 4.7 Extra High' },
      { id: 'claude-4.5-sonnet-thinking', label: 'Claude 4.5 Sonnet Thinking' }
    ]
  };
  assert.deepEqual(choices(cursorCatalog, 'cursor', 'model', 'effort', 'grok-4.7-high', ''), []);
  assert.deepEqual(choices(cursorCatalog, 'cursor', 'family', 'effort', 'grok', ''), []);
  assert.deepEqual(choices(cursorCatalog, 'cursor', 'model', 'name', '', '').map(c => c.value), [
    'grok-4.7-high', 'grok-4.7-xhigh', 'claude-4.5-sonnet-thinking'
  ]);
  assert.deepEqual(choices(cursorCatalog, 'cursor', 'family', 'name', '', '').map(c => c.value), [
    'grok-4.7-high', 'grok-4.7-xhigh', 'sonnet-thinking'
  ]);

  // Jiuwen never returns effort choices.
  assert.deepEqual(choices({ models: [{ id: 'deepseek-v3', efforts: ['high'] }], efforts: ['high'] }, 'jiuwen', 'model', 'effort', 'deepseek-v3', ''), []);

  // Existing agy behavior stays intact.
  const agyCatalog = { models: [{ id: 'gemini-4-neon-high' }, { id: 'gemini-4-neon-xhigh' }, { id: 'gemini-4-raw' }] };
  assert.deepEqual(choices(agyCatalog, 'agy', 'family', 'name', '', 'xhigh').map(c => [c.value, c.hint]), [['neon', 'gemini-4-neon-xhigh']]);
  assert.deepEqual(choices(agyCatalog, 'agy', 'family', 'effort', 'neon', ''), [{ value: 'high' }, { value: 'xhigh' }]);
  assert.deepEqual(choices(agyCatalog, 'agy', 'model', 'effort', 'gemini-4-neon-high', ''), []);
});

test('limitsPane edits stop_monthly only on pools that include it and resetLimitsDefaults restores safely', () => {
  setLanguage('zh');
  const limits = {
    codex: { stop_5h: 5, stop_weekly: 10 },
    gemini: { stop_5h: 1, stop_weekly: 1 },
    '3p': { stop_5h: 1, stop_weekly: 1 },
    claude: { stop_5h: 1, stop_weekly: 8 },
    opencode: { stop_5h: 2, stop_weekly: 4, stop_monthly: 12 },
    cursor: { stop_5h: 1, stop_weekly: 1, stop_monthly: 15 }
  };
  const html = limitsPane({ limits });
  assert.match(html, /dp-limits-monthly/);
  assert.doesNotMatch(html, /data-pool="codex" data-limit="stop_monthly"/);
  assert.doesNotMatch(html, /data-pool="gemini" data-limit="stop_monthly"/);
  assert.doesNotMatch(html, /data-pool="3p" data-limit="stop_monthly"/);
  assert.doesNotMatch(html, /data-pool="claude" data-limit="stop_monthly"/);
  assert.match(html, /data-pool="opencode" data-limit="stop_monthly"[^>]*value="12"/);
  assert.match(html, /data-pool="cursor" data-limit="stop_monthly"[^>]*value="15"/);
  // Preserves pool order: codex -> gemini -> 3p -> claude -> opencode -> cursor.
  const labels = [...html.matchAll(/<strong>([^<]+)<\/strong>/g)].map(m => m[1]);
  assert.deepEqual(labels, ['Codex', 'Antigravity · Gemini', 'Antigravity · Claude', 'Claude Code', 'OpenCode', 'Cursor']);

  resetLimitsDefaults(limits);
  assert.deepEqual(limits, {
    codex: { stop_5h: 1, stop_weekly: 1 },
    gemini: { stop_5h: 1, stop_weekly: 1 },
    '3p': { stop_5h: 1, stop_weekly: 1 },
    claude: { stop_5h: 1, stop_weekly: 1 },
    opencode: { stop_5h: 1, stop_weekly: 1, stop_monthly: 1 },
    cursor: { stop_5h: 1, stop_weekly: 1, stop_monthly: 1 }
  });
  assert.equal(Object.hasOwn(limits.codex, 'stop_monthly'), false);

  // Without stop_monthly on any pool, the 2-column layout stays unchanged.
  const legacyHtml = limitsPane({ limits: { codex: { stop_5h: 1, stop_weekly: 1 }, claude: { stop_5h: 1, stop_weekly: 1 } } });
  assert.doesNotMatch(legacyHtml, /dp-limits-monthly/);
});

test('previewPane renders unsupported_effort, unconfigured and new tool names in ZH and EN', () => {
  const role = { id: 'ordinary', name: '常规任务', enabled: true };
  const preview = {
    fallback: false,
    decision: 'external',
    candidates: [
      { priority: 1, tool: 'codex', model: 'gpt-6.10-astra', effort: 'xhigh', selected: true, reason: '' },
      { priority: 2, tool: 'jiuwen', model: 'deepseek-v3', effort: 'high', selected: false, reason: 'unsupported_effort' },
      { priority: 3, tool: 'dsh', model: 'deepseek/deepseek-reasoner', effort: null, selected: false, reason: 'unconfigured' }
    ]
  };
  setLanguage('zh');
  const zh = previewPane(role, preview, false);
  assert.match(zh, /JiuwenSwarm deepseek-v3/);
  assert.match(zh, /不支持该强度/);
  assert.match(zh, /DeepSeek Harness deepseek\/deepseek-reasoner/);
  assert.match(zh, /未配置/);
  assert.equal(reason('unsupported_effort'), '不支持该强度');
  assert.equal(reason('unconfigured'), '未配置');

  setLanguage('en');
  const en = previewPane(role, preview, false);
  assert.match(en, /Unsupported effort/);
  assert.match(en, /Not configured/);
  assert.equal(reason('unsupported_effort'), 'Unsupported effort');
});

test('quotaPage omits collapsible inactive bars, shows monthly only when present, merges uninstalled/unconfigured list and notes, and distinguishes dash vs zero', () => {
  const now = 1798850000;
  const allPools = EXPECTED_POOLS.map(id => {
    const tool = (id === 'gemini' || id === '3p') ? 'agy' : id;
    if (id === 'codex') {
      return makePool('codex', 'codex', {
        billing: 'plan', enabled: true, status: 'available', source: 'codex_app_server',
        five_hour: { left: 82, reset: now + 7200, percent_per_hour: 6 },
        weekly: { left: 64, reset: now + 200000, percent_per_hour: 0.4 }
      });
    }
    if (id === 'gemini' || id === '3p') {
      return makePool(id, 'agy', { billing: 'plan', enabled: false, status: 'disabled', source: 'antigravity_cli' });
    }
    if (id === 'claude') {
      return makePool('claude', 'claude', { billing: 'metered', enabled: true, status: 'metered', source: 'claude_status_line' });
    }
    if (id === 'opencode') {
      return makePool('opencode', 'opencode', { billing: 'plan', enabled: true, status: 'unknown_quota', source: 'unsupported' });
    }
    return makePool(id, tool);
  });

  const allUsage = EXPECTED_TOOLS.map(tool => {
    if (tool === 'codex') {
      return makeUsage('codex', { status: 'available', daily: makeDays([0, 1200, null, 3400, null, null, 500]), total_tokens: 5100, rate_days: 2, tokens_per_day: 2300 });
    }
    if (tool === 'agy') return makeUsage('agy', { status: 'partial', daily: makeDays([100]), total_tokens: 100 });
    if (tool === 'claude') return makeUsage('claude', { status: 'no_data' });
    if (tool === 'opencode') return makeUsage('opencode', { status: 'unsupported', detail: 'cursor_no_local_token_usage' });
    if (tool === 'cursor') {
      // Unconfigured in dispatch, but has local usage -> stays in active tables!
      return makeUsage('cursor', { status: 'available', daily: makeDays([null, null, null, null, null, 0, 0]), total_tokens: 0 });
    }
    if (tool === 'hermes') return makeUsage('hermes', { status: 'no_data', detail: 'hermes_call_logs_only' });
    if (tool === 'dsh') return makeUsage('dsh', { status: 'no_data', detail: 'dsh_compressed_logs_require_python_314' });
    return makeUsage(tool, { status: tool === 'muse' ? 'unsupported' : 'no_data' });
  });

  const installers = Object.fromEntries(Object.keys(agents.names).map(id => [
    id, { command: `install-${id}`, guide: `https://example.com/${id}`, first_run: id, needs: '' }
  ]));
  // cursor is uninstalled despite having historical local usage; muse & nanobot are installed but unconfigured;
  // codex, antigravity, claude-code, opencode are installed and active; hermes finished installing in this run.
  const available = Object.fromEntries(Object.keys(agents.names).map(id => [
    id,
    ['codex', 'antigravity', 'claude-code', 'opencode', 'muse', 'nanobot', 'hermes'].includes(id)
      ? { available: true, version: '1.0.0' }
      : { available: false, version: '' }
  ]));
  const states = { hermes: { state: 'installed', output: 'ok', message: '' } };

  setLanguage('zh');
  const html = quotaPage(
    { report: { checked_at: now, pools: allPools, usage: allUsage } },
    true,
    info => installSection({ installers, states }, available, true, info)
  );

  // Without any active monthly reading, monthly column takes no space.
  assert.doesNotMatch(html, /has-monthly/);
  assert.doesNotMatch(html, /<span>每月<\/span>/);
  // Old collapsible sections are gone.
  assert.doesNotMatch(html, /quota-inactive-pools/);
  assert.doesNotMatch(html, /quota-inactive-usage/);
  assert.doesNotMatch(html, /未配置且无用量的平台/);
  // Merged section title and copy.
  assert.match(html, /未安装或未配置的平台/);
  assert.match(html, /已安装 7\/14/);
  // Uninstalled platform with historical usage (cursor) still appears as an install row with install button.
  assert.match(html, /data-platform="cursor" data-install="cursor" data-state=""[\s\S]*?未安装[\s\S]*?data-install-action="start"/);
  // Installed-but-unconfigured platforms (muse, nanobot) appear once as compact rows with no button/command and carry merged notes.
  assert.equal((html.match(/data-platform="muse"/g) || []).length, 1);
  assert.match(html, /is-compact" data-platform="muse"[\s\S]*?无可靠来源[\s\S]*?未配置/);
  assert.doesNotMatch(html, /data-install="muse"/);
  assert.match(html, /is-compact" data-platform="nanobot"[\s\S]*?无自动读数[\s\S]*?无记录[\s\S]*?未配置/);
  // Notes also appear on uninstalled rows (dsh tooltip, hermes tooltip).
  assert.match(html, /data-install="dsh"[\s\S]*?DeepSeek Harness 压缩日志需要 Python 3\.14\+/);
  assert.match(html, /data-install="hermes" data-state="installed"[\s\S]*?仅统计 Hermes 写入的调用日志/);
  // Order: uninstalled + installed-this-run rows (cursor, hermes, kimi...) appear BEFORE installed-unconfigured rows (muse, nanobot).
  assert.ok(html.indexOf('data-platform="hermes"') < html.indexOf('data-platform="muse"'));
  assert.ok(html.indexOf('data-platform="kimi"') < html.indexOf('data-platform="muse"'));
  // Installed and active platforms (codex, antigravity, claude-code, opencode) are not listed in #quota-installs.
  for (const id of ['codex', 'antigravity', 'claude-code', 'opencode']) {
    assert.doesNotMatch(html, new RegExp(`data-platform="${id}"`));
  }
  // OpenCode has source=unsupported and no window -> shows "无自动读数" and explicit-file footnote.
  assert.match(html, /无自动读数/);
  assert.match(html, /无自动读数的平台仍可通过显式额度文件提供额度。/);
  // Usage distinguishes partial / no_data / unsupported and surfaces detail tooltips.
  assert.match(html, /q-usage-partial">部分记录/);
  assert.match(html, /q-usage-nodata">无记录/);
  assert.match(html, /q-usage-unsupported" title="Cursor 不记录本机 Token 用量">无可靠来源/);
  // Dash != zero: 0 renders "0" with <progress value="0">, null renders "—" with no <progress>.
  assert.match(html, /<td><span title="2027-01-01 · 0">0<\/span><progress max="3400" value="0"><\/progress><\/td>/);
  assert.match(html, /<td><span class="q-empty" title="2027-01-03 · 无可用读数">—<\/span><\/td>/);
  assert.match(html, /<td><b>0<\/b><\/td>/); // cursor's total_tokens === 0 is shown as 0, not —.
  assert.match(html, /横线表示无可用读数，不等于零。/);

  // Antigravity with two unconfigured pools (gemini + 3p) still produces a single platform row when installed & unconfigured.
  const agyInactivePools = allPools.map(p => p.tool === 'agy' ? makePool(p.id, 'agy') : p);
  const agyInactiveUsage = allUsage.map(u => u.tool === 'agy' ? makeUsage('agy') : u);
  const agyHtml = quotaPage(
    { report: { checked_at: now, pools: agyInactivePools, usage: agyInactiveUsage } },
    true,
    info => installSection({ installers }, available, true, info)
  );
  assert.equal((agyHtml.match(/data-platform="antigravity"/g) || []).length, 1);
  assert.match(agyHtml, /is-compact" data-platform="antigravity"[\s\S]*?未配置/);

  // When report is missing and all platforms are installed, render neither a list nor the "all configured" message.
  const allInstalled = Object.fromEntries(Object.keys(agents.names).map(id => [id, { available: true, version: '1.0.0' }]));
  const pendingHtml = quotaPage({ loading: true }, true, info => installSection({ installers }, allInstalled, true, info));
  assert.doesNotMatch(pendingHtml, /install-list/);
  assert.doesNotMatch(pendingHtml, /支持的平台都已安装并配置。/);

  // When report arrived and every platform is installed & active, show the completed empty state.
  const allActivePools = EXPECTED_POOLS.map(id => makePool(id, (id === 'gemini' || id === '3p') ? 'agy' : id, { billing: 'metered', enabled: true, status: 'metered' }));
  const doneHtml = quotaPage({ report: { checked_at: now, pools: allActivePools, usage: allUsage } }, true, info => installSection({ installers }, allInstalled, true, info));
  assert.match(doneHtml, /支持的平台都已安装并配置。/);

  // Explicit quota file gives copilot a monthly window -> monthly column appears with stop_monthly!
  // Also verify left === 0 triggers .below even when stop_monthly === 0 (matches backend dispatch._quota).
  const withMonthlyPools = allPools.map(pool => pool.id === 'copilot'
    ? makePool('copilot', 'copilot', {
        billing: 'plan', enabled: true, status: 'available', source: 'quota_file',
        limits: { stop_5h: 1, stop_weekly: 1, stop_monthly: 7 },
        monthly: { left: 73.5, reset: now + 864000, percent_per_hour: null }
      })
    : pool.id === 'kimi'
      ? makePool('kimi', 'kimi', {
          billing: 'plan', enabled: true, status: 'below_limit', source: 'quota_file',
          limits: { stop_5h: 0, stop_weekly: 0, stop_monthly: 0 },
          monthly: { left: 0, reset: now + 864000, percent_per_hour: null }
        })
      : pool);
  const monthlyHtml = quotaPage({ report: { checked_at: now, pools: withMonthlyPools, usage: allUsage } }, true, info => installSection({ installers, states }, available, true, info));
  assert.match(monthlyHtml, /q-grid has-monthly/);
  assert.match(monthlyHtml, /<span>每月<\/span>/);
  assert.match(monthlyHtml, /73\.5%/);
  assert.match(monthlyHtml, /停派线 7%/);
  assert.match(monthlyHtml, /q-window below[\s\S]*?<strong>0%<\/strong>/);

  // English rendering uses EN translations cleanly.
  setLanguage('en');
  const enHtml = quotaPage({ report: { checked_at: now, pools: withMonthlyPools, usage: allUsage } }, true, info => installSection({ installers, states }, available, true, info));
  assert.match(enHtml, /<span>Monthly<\/span>/);
  assert.match(enHtml, /Not installed or not configured/);
  assert.match(enHtml, /Not installed/);
  assert.match(enHtml, /Not configured/);
  assert.match(enHtml, /No auto reader/);
  assert.match(enHtml, /No reliable source/);
  assert.match(enHtml, /No data/);
  assert.match(enHtml, /Partial data/);
  assert.match(enHtml, /not zero/);
  const enDoneHtml = quotaPage({ report: { checked_at: now, pools: allActivePools, usage: allUsage } }, true, info => installSection({ installers }, allInstalled, true, info));
  assert.match(enDoneHtml, /All supported platforms are installed and configured\./);
});

test('each platform updates as it answers, and keeps its last reading with that time until then', () => {
  const now = 1798850000;
  const plan = { billing: 'plan', enabled: true }, unknown = { ...plan, status: 'unknown_quota' };
  const weekly = (left, reset = now + 200000) => ({ weekly: { left, reset, percent_per_hour: 1 } });
  const row = (report, loading = true) => Object.fromEntries(quotaPage({ report, loading }, true).split('<div class="q-row">').slice(1)
    .map((html, index) => [report.pools[index].id, html.replace(/<section class="q-usage">[\s\S]*/, '')]));
  setLanguage('zh');
  assert.match(quotaPage({ loading: true }, true), /正在查询额度与本机用量…/);

  // First visit: local rows appear, then each tool on its own.
  const local = { checked_at: now, usage: [], checking: ['codex', 'agy'], pools: [makePool('codex', 'codex', unknown),
    makePool('gemini', 'agy', unknown), makePool('3p', 'agy', unknown), makePool('claude', 'claude', { billing: 'metered', enabled: true, status: 'metered' })] };
  const first = withLocal(local);
  assert.match(quotaPage({ report: first, loading: true }, true), /role="status">正在查询 Codex、Antigravity…</);
  assert.match(row(first).codex, /正在查询…/);
  assert.match(row(first).claude, /按量计费/);
  const codex = withTool(first, 'codex', { checked_at: now + 2, pools: [makePool('codex', 'codex', { ...plan, status: 'available', ...weekly(64) })] });
  assert.match(quotaPage({ report: codex, loading: true }, true), /role="status">正在查询 Antigravity…</);
  assert.match(row(codex).codex, /可派发[\s\S]*64%/);
  assert.match(row(codex).gemini, /正在查询…/);
  const done = withTool(codex, 'agy', { checked_at: now + 8, pools: [makePool('gemini', 'agy', { ...plan, status: 'available', ...weekly(30, now + 60) }), makePool('3p', 'agy', { ...plan, status: 'available', ...weekly(90) })] });
  assert.deepEqual([done.checking, done.checked_at], [[], now + 8]);
  assert.match(quotaPage({ report: done }, true), /role="status">更新于 /);

  // Next visit: last readings at once, a window that has reset since is greyed, and new limits apply.
  const reopened = recheck(done, now + 60);
  assert.deepEqual(reopened.checking, ['codex', 'agy']);
  assert.match(row(reopened).codex, /正在查询…[\s\S]* 的读数[\s\S]*64%/);
  assert.match(row(reopened).gemini, /q-window stale/);
  assert.match(row(reopened)['3p'], /q-window "/);
  const limits = { stop_5h: 1, stop_weekly: 70 };
  const second = withLocal({ ...local, pools: local.pools.map(pool => ({ ...pool, limits })) }, reopened);
  assert.match(row(second).codex, /q-window below[\s\S]*64%[\s\S]*停派线 70%/);
  // No answer: the old reading stays, marked as out of date. Without one, the quota is unknown.
  assert.match(row(withTool(second, 'codex')).codex, /读数过期[\s\S]*64%/);
  assert.match(row(withTool(first, 'codex')).codex, /额度未知/);
});

test('every t() Chinese key used by dispatch, quota, install and canvas renderer modules has an English translation', () => {
  setLanguage('en');
  const files = ['funekoz.mjs', 'install.mjs', 'dispatch-editor.mjs', 'dispatch-picker.mjs', 'canvas.mjs'];
  const missing = [];
  for (const name of files) {
    const src = fs.readFileSync(path.join(desktopDir, 'renderer', name), 'utf8');
    for (const match of src.matchAll(/\bt\(\s*'([^']+)'/g)) {
      const key = match[1];
      if (!Object.hasOwn(EN, key)) missing.push(`${name}: ${key}`);
    }
  }
  assert.deepEqual(missing, []);
  // Also verify every dynamic string mapped into t() via lookup tables.
  for (const key of ['角色与模型', '先问我', '派发预览', '5 小时', '每周', '每月', '可派发', '低于停派线',
    '额度未知', '读数过期', '按量计费', '已停用', '未配置', '工具不可用', '型号已停用', '找不到型号', '暂不支持', '不支持该强度',
    'Cursor 不记录本机 Token 用量', '仅统计 Hermes 写入的调用日志', 'DeepSeek Harness 压缩日志需要 Python 3.14+']) {
    assert.ok(Object.hasOwn(EN, key), `locale-en.json contains ${key}`);
    assert.notEqual(t(key), key, `English translation differs from Chinese for ${key}`);
  }
});
