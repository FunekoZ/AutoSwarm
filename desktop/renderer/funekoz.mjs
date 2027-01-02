import { icon } from './icons.mjs';
import { t, locale } from './i18n.mjs';
import { providers, logoFile } from './model.mjs';

export const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const TOOL_ORDER = ['codex', 'agy', 'claude', 'opencode', 'cursor', 'copilot', 'muse', 'codebuddy', 'hermes', 'nanobot', 'dsh', 'grok', 'kimi', 'jiuwen'];
const providerKey = tool => ({ claude: 'claude-code', agy: 'antigravity' })[tool] || tool;
export const tools = Object.fromEntries(TOOL_ORDER.map(key => [key, providers[providerKey(key)] || key]));
export const pools = Object.fromEntries(TOOL_ORDER.flatMap(key =>
  key === 'agy' ? [['gemini', 'Antigravity · Gemini'], ['3p', 'Antigravity · Claude']] : [[key, tools[key]]]
));
const causes = {
  available:'可派发', below_limit:'低于停派线', unknown_quota:'额度未知', stale:'读数过期', metered:'按量计费',
  disabled:'已停用', unconfigured:'未配置', unavailable:'工具不可用', model_disabled:'型号已停用',
  model_unavailable:'找不到型号', unsupported_tool:'暂不支持', unsupported_effort:'不支持该强度'
};
export const reason = code => t(causes[code] || code);
const num = (n, digits = 1) => n == null ? '—' : n.toLocaleString(locale(), {maximumFractionDigits:digits});
const date = seconds => new Date(seconds*1000).toLocaleString(locale(),{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
const iconFor = tool => `<img alt="" class="provider-logo" src="../assets/agents/${logoFile(providerKey(tool))}">`;
const amount = n => Math.min(100,Math.max(0,Number(n)||0));
const hasWindow = (pool, key) => pool.billing !== 'metered' && pool.enabled && !!pool[key];
const hasAnyWindow = pool => hasWindow(pool, 'five_hour') || hasWindow(pool, 'weekly') || hasWindow(pool, 'monthly');
const hasUsageData = row => !!row && (row.total_tokens != null || row.status === 'partial' || (Array.isArray(row.daily) && row.daily.some(d => d.tokens != null)));

function windowCell(pool, key, limit, period) {
  const entry = pool[key];
  const inner = (pool.billing === 'metered' || !pool.enabled || !entry) ? '<span class="q-empty">—</span>' : (() => {
    const left = amount(entry.left);
    const tone = pool.stale ? 'stale' : (left === 0 || left < (pool.limits?.[limit] ?? 1)) ? 'below' : '';
    const rate = entry.percent_per_hour;
    return `<div class="q-window ${tone}">
      <div><strong>${num(left)}%</strong><span>${entry.reset ? t('重置于 {time}',{time:date(entry.reset)}) : t('重置时间未知')}</span></div>
      <meter min="0" max="100" value="${left}" aria-label="${t('剩余额度')}"></meter>
      <small class="q-meta"><span>${rate == null ? t('暂无消耗速度') : t('平均消耗 {rate} 个百分点/小时',{rate:num(rate,2)})}</span>
        <span>${t('停派线 {limit}%',{limit:num(pool.limits?.[limit] ?? 1, 3)})}</span></small>
    </div>`;
  })();
  return `<div class="q-cell" data-period="${escape(t(period))}">${inner}</div>`;
}

function sourceNote(pool) {
  if (pool.source !== 'unsupported' || pool.billing === 'metered' || hasAnyWindow(pool)) return '';
  return `<span class="q-source" title="${escape(t('无自动读数源，可由显式额度文件提供'))}">${t('无自动读数')}</span>`;
}

const usageDetails = {
  cursor_no_local_token_usage: 'Cursor 不记录本机 Token 用量',
  hermes_call_logs_only: '仅统计 Hermes 写入的调用日志',
  dsh_compressed_logs_require_python_314: 'DeepSeek Harness 压缩日志需要 Python 3.14+'
};
function usageStatusBadge(status, detail) {
  const tip = usageDetails[detail] ? ` title="${escape(t(usageDetails[detail]))}"` : '';
  if (status === 'partial') return `<small class="q-usage-partial"${tip}>${t('部分记录')}</small>`;
  if (status === 'unsupported') return `<small class="q-usage-unsupported"${tip}>${t('无可靠来源')}</small>`;
  if (status === 'no_data') return `<small class="q-usage-nodata"${tip}>${t('无记录')}</small>`;
  return '';
}

function usageDayCell(day, max, status) {
  if (day.tokens == null) {
    const note = status === 'unsupported' ? t('无可靠来源') : t('无可用读数');
    return `<td><span class="q-empty" title="${escape(day.date)} · ${escape(note)}">—</span></td>`;
  }
  return `<td><span title="${escape(day.date)} · ${num(day.tokens,0)}">${num(day.tokens,0)}</span><progress max="${max}" value="${day.tokens}"></progress></td>`;
}

function usageTable(active) {
  const max = Math.max(1, ...active.flatMap(row => (row.daily || []).map(d => d.tokens || 0)));
  const dates = active[0]?.daily || [];
  const table = active.length ? `<div class="q-table"><table><thead><tr><th>${t('平台')}</th>${dates.map(d=>`<th>${escape(d.date.slice(5).replace('-', '/'))}</th>`).join('')}<th>${t('合计')}</th><th>${t('日均')}</th></tr></thead>
    <tbody>${active.map(row=>`<tr><th>${iconFor(row.tool)}${escape(tools[row.tool] || row.tool)}${usageStatusBadge(row.status, row.detail)}</th>
      ${(row.daily || []).map(day=>usageDayCell(day, max, row.status)).join('')}
      <td>${row.total_tokens == null ? '<span class="q-empty">—</span>' : `<b>${num(row.total_tokens,0)}</b>`}</td>
      <td>${row.tokens_per_day == null ? '<span class="q-empty">—</span>' : num(row.tokens_per_day,0)}</td></tr>`).join('')}</tbody></table></div>`
    : `<p class="q-empty-state">${t('近 7 天暂无已配置或有记录的平台用量。')}</p>`;
  return `<section class="q-usage"><h2>${t('本机用量')} <small>${t('近 7 天 · Token')}</small></h2>
    ${table}
    <p>${t('仅统计本机日志。日均按有记录的完整日期计算，至少需要两天。横线表示无可用读数，不等于零。')}</p></section>`;
}

// Each platform is asked on its own and `report.checking` names the tools still being asked, so a row
// changes as soon as its platform answers. Until then it keeps its last reading, marked with that reading's time.
const expired = (pool, now) => [pool.five_hour, pool.weekly, pool.monthly].some(window => window?.reset && window.reset <= now);
/** The last report, shown while a new check starts. */
export function recheck(last, now = Date.now() / 1000) {
  return {...last, checking: [...new Set(last.pools.filter(pool => pool.enabled && pool.billing === 'plan').map(pool => pool.tool))],
    pools: last.pools.map(pool => expired(pool, now) ? {...pool, stale:true} : pool)};
}
/** What this computer knows by itself, with the last readings of the tools it still has to ask. */
export function withLocal(local, last) {
  const earlier = new Map((last?.pools || []).filter(hasAnyWindow).map(pool => [pool.id, pool]));
  return {...local, pools: local.pools.map(pool => local.checking?.includes(pool.tool) && earlier.has(pool.id)
    ? {...earlier.get(pool.id), limits: pool.limits} : pool)};
}
/** One tool's answer; with none, its last reading is out of date. */
export function withTool(report, tool, answer) {
  const fresh = new Map((answer?.pools || []).map(pool => [pool.id, {...pool, checked_at: answer.checked_at}]));
  const unanswered = pool => hasAnyWindow(pool) ? {...pool, stale:true, status:'stale'} : pool;
  return {...report, checked_at: answer?.checked_at || report.checked_at, checking: report.checking.filter(key => key !== tool),
    pools: report.pools.map(pool => pool.tool === tool ? fresh.get(pool.id) || unanswered(pool) : pool)};
}
function poolStatus(pool, checking) {
  if (!checking) return `<span class="q-status ${escape(pool.status)}">${escape(reason(pool.status))}</span>${sourceNote(pool)}`;
  return `<span class="q-status checking">${t('正在查询…')}</span>${pool.checked_at && hasAnyWindow(pool) ? `<span class="q-source">${t('{time} 的读数', {time:date(pool.checked_at)})}</span>` : ''}`;
}

export function quotaPage({report, loading, error}, ready, extra = () => '') {
  const checking = loading && report?.checking || [];
  const controls = `<div class="q-actions">
    <span role="status">${!ready ? t('正在连接记录目录…') : loading ? checking.length ? t('正在查询 {agents}…',{agents:checking.map(tool=>tools[tool] || tool).join(t('、'))}) : t('正在查询额度与本机用量…') : report ? t('更新于 {time}',{time:date(report.checked_at)}) : ''}</span>
    <button type="button" class="small-button" data-action="quota-installs" ${ready?'':'disabled'}>${icon('download')}${t('安装 CLI')}</button>
    <button class="small-button" data-action="quota-limits" aria-haspopup="dialog" ${ready?'':'disabled'}>${icon('settings')}${t('额度停派线')}</button>
    <button class="small-button" data-action="quota-refresh" ${!ready || loading?'disabled':''}>${icon('reload')}${t('刷新')}</button>
  </div>`;
  let body = '', platformInfo = null;
  if (report) {
    const allPools = report.pools || [];
    const allUsage = report.usage || [];
    const activeTools = new Set();
    for (const pool of allPools) if (pool.status !== 'unconfigured' || hasAnyWindow(pool)) activeTools.add(pool.tool);
    for (const row of allUsage) if (hasUsageData(row)) activeTools.add(row.tool);
    const activePools = allPools.filter(pool => activeTools.has(pool.tool));
    const activeUsage = allUsage.filter(row => activeTools.has(row.tool));
    const inactive = new Set();
    const notes = {};
    const addNote = (tool, html) => {
      if (!html) return;
      const id = providerKey(tool);
      (notes[id] ||= []).push(html);
    };
    const seenUnsupported = new Set();
    for (const pool of allPools) {
      if (!activeTools.has(pool.tool)) inactive.add(providerKey(pool.tool));
      if (!seenUnsupported.has(pool.tool)) {
        const note = sourceNote(pool);
        if (note) { seenUnsupported.add(pool.tool); addNote(pool.tool, note); }
      }
    }
    for (const row of allUsage) {
      if (!activeTools.has(row.tool)) inactive.add(providerKey(row.tool));
      addNote(row.tool, usageStatusBadge(row.status, row.detail));
    }
    platformInfo = { inactive, notes };
    const showMonthly = activePools.some(pool => hasWindow(pool, 'monthly'));
    const hasUnsupportedSource = allPools.some(pool => pool.source === 'unsupported');
    const poolGrid = activePools.length ? `<div class="q-grid${showMonthly ? ' has-monthly' : ''}">
        <div class="q-row q-head"><span>${t('额度池')}</span><span>${t('5 小时')}</span><span>${t('每周')}</span>${showMonthly ? `<span>${t('每月')}</span>` : ''}</div>
        ${activePools.map(pool=>`<div class="q-row"><div class="q-name">${iconFor(pool.tool)}<div><b>${escape(pools[pool.id] || pool.id)}</b>
          <div class="q-badges">${poolStatus(pool, checking.includes(pool.tool))}</div></div></div>
          ${windowCell(pool,'five_hour','stop_5h','5 小时')}${windowCell(pool,'weekly','stop_weekly','每周')}${showMonthly ? windowCell(pool,'monthly','stop_monthly','每月') : ''}</div>`).join('')}
      </div>` : `<p class="q-empty-state">${t('暂无已配置或有本机用量的平台。')}</p>`;
    body = `<section><h2>${t('套餐剩余额度')}</h2>
      ${poolGrid}
      <p>${t('按平台返回的重置时间计算本周期平均消耗。派发时会重新查询额度。')}${hasUnsupportedSource ? ' ' + t('无自动读数的平台仍可通过显式额度文件提供额度。') : ''}</p></section>
      ${usageTable(activeUsage)}`;
  }
  return `<div class="conversation-scroll quota-scroll"><div class="q-page">${controls}
    ${error ? `<p class="q-error" role="alert">${escape(error)}</p>` : ''}
    ${body}${extra(platformInfo)}
    </div></div>`;
}

const providerName = call => providers[call.task.provider] || call.task.provider;
export function handoffStatus(node) {
  const link = node.handoff;
  if (!link) return null;
  const {source,target} = link;
  if (!target) return {label:t('额度耗尽'), kind:'failed'};
  if (node.calls.includes(source)) return {label:t('已转交 {agent}', {agent:providerName(target)}),kind:'completed'};
  if (node.state === 'running') return {label:t('断额接续中'),kind:'running'};
  if (node.state === 'completed') return {label:t('接续完成'),kind:'completed'};
  return null; // Keep the new agent's actionable approval, failure or cancellation.
}

function checkpoint({source,target}, node) {
  const progress = source.result?.checkpoint || {};
  const other = node.calls.includes(source) ? target : source;
  const names = {completed:'已完成',pending:'待处理',inProgress:'进行中',in_progress:'进行中',unconfirmed:'未确认',failed:'失败',declined:'已拒绝',fileChange:'修改文件',commandExecution:'执行命令',mcpToolCall:'调用工具'};
  const label = s => escape(names[s] ? t(names[s]) : s);
  const rows = [...(Array.isArray(progress.plan)?progress.plan:[]), ...(Array.isArray(progress.steps)?progress.steps:[])].filter(Boolean);
  return `<section class="q-link">
    <div><strong>${escape(providerName(source))}${target ? ' → '+escape(providerName(target)) : ''}</strong>
      ${other ? `<button class="small-button" data-detail="${escape(other.agent_id || other.id)}">${node.calls.includes(source)?t('查看接手任务'):t('查看原任务')}</button>` : ''}
    </div><p>${target ? t('原任务的套餐额度耗尽，已交给新的会话。') : t('套餐额度耗尽，尚未看到接续记录。')}</p>
    ${rows.length ? `<h4>${t('断点记录')}</h4><ul>${rows.map(s=>`<li>${label(s.status)} · ${label(s.step || s.action)} ${Array.isArray(s.files) ? escape(s.files.join(' · ')) : ''}</li>`).join('')}</ul>` : `<p>${t('没有记录到计划或操作。')}</p>`}
  </section>`;
}
export function handoffDetails(node) {
  return [...new Set([node.handoffFrom, node.handoff])].filter(link=>link?.source).map(link=>checkpoint(link,node)).join('');
}
