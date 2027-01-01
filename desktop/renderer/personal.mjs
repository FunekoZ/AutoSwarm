import { icon } from './icons.mjs';
import { t, locale } from './i18n.mjs';
import { providers, logoFile } from './model.mjs';

export const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
export const tools = { codex: 'Codex', agy: 'Antigravity', claude: 'Claude Code' };
export const pools = {codex: 'Codex', gemini: 'Antigravity · Gemini', get '3p'(){return 'Antigravity · '+t('第三方模型');}, claude: 'Claude Code'};
const causes = {
  available:'可派发', below_limit:'低于停派线', unknown_quota:'额度未知', stale:'读数过期', metered:'按量计费',
  disabled:'已停用', unconfigured:'未配置', unavailable:'工具不可用', model_disabled:'型号已停用',
  model_unavailable:'找不到型号', unsupported_tool:'暂不支持'
};
export const reason = code => t(causes[code] || code);
const num = (n, digits = 1) => n == null ? '—' : n.toLocaleString(locale(), {maximumFractionDigits:digits});
const date = seconds => new Date(seconds*1000).toLocaleString(locale(),{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
const iconFor = tool => `<img alt="" class="provider-logo" src="../assets/agents/${logoFile(({claude:'claude-code', agy:'antigravity'})[tool] || tool)}">`;
const amount = n => Math.min(100,Math.max(0,Number(n)||0));

function windowCell(pool, key, limit) {
  const entry = pool[key];
  if (pool.billing === 'metered' || !pool.enabled || !entry) return '<span class="q-empty">—</span>';
  const left = amount(entry.left);
  const tone = pool.stale ? 'stale' : left < (pool.limits?.[limit] ?? 1) ? 'below' : '';
  const rate = entry.percent_per_hour;
  return `<div class="q-window ${tone}">
    <div><strong>${num(left)}%</strong><span>${entry.reset ? t('重置于 {time}',{time:date(entry.reset)}) : t('重置时间未知')}</span></div>
    <meter min="0" max="100" value="${left}" aria-label="${t('剩余额度')}"></meter>
    <small>${rate == null ? t('暂无消耗速度') : t('平均消耗 {rate} 个百分点/小时',{rate:num(rate,2)})}</small>
  </div>`;
}

function usageTable(rows) {
  const max = Math.max(1,...rows.flatMap(row=>row.daily.map(d=>d.tokens||0)));
  const dates = rows[0]?.daily || [];
  return `<section class="q-usage"><h2>${t('本机用量')} <small>${t('近 7 天 · Token')}</small></h2>
    <div class="q-table"><table><thead><tr><th>${t('平台')}</th>${dates.map(d=>`<th>${escape(d.date.slice(5).replace('-', '/'))}</th>`).join('')}<th>${t('合计')}</th><th>${t('日均')}</th></tr></thead>
    <tbody>${rows.map(row=>`<tr><th>${iconFor(row.tool)}${tools[row.tool]} ${row.status === 'partial' ? `<small>${t('部分记录')}</small>` : ''}</th>
      ${row.daily.map(day=>`<td><span title="${escape(day.date)} · ${num(day.tokens,0)}">${num(day.tokens,0)}</span><progress max="${max}" value="${day.tokens||0}"></progress></td>`).join('')}
      <td><b>${num(row.total_tokens,0)}</b></td><td>${num(row.tokens_per_day,0)}</td></tr>`).join('')}</tbody></table></div>
    <p>${t('仅统计本机日志。日均按有记录的完整日期计算，至少需要两天。横线表示没有可用读数。')}</p></section>`;
}

export function quotaPage({report, loading, error}, ready) {
  const controls = `<div class="q-actions">
    <span role="status">${!ready ? t('正在连接记录目录…') : loading ? t('正在查询额度与本机用量…') : report ? t('更新于 {time}',{time:date(report.checked_at)}) : ''}</span>
    <button class="small-button" data-action="dispatch-settings" ${ready?'':'disabled'}>${icon('settings')}${t('自动派发')}</button>
    <button class="small-button" data-action="dispatch-settings" data-pane="limits" ${ready?'':'disabled'}>${t('停派线')}</button>
    <button class="small-button" data-action="quota-refresh" ${!ready || loading?'disabled':''}>${icon('reload')}${t('刷新')}</button>
  </div>`;
  return `<div class="conversation-scroll quota-scroll"><div class="q-page">${controls}
    ${error ? `<p class="q-error" role="alert">${escape(error)}</p>` : ''}
    ${report ? `<section><h2>${t('套餐剩余额度')}</h2>
      <div class="q-grid">
        <div class="q-row q-head"><span>${t('额度池')}</span><span>${t('5 小时')}</span><span>${t('每周')}</span></div>
        ${report.pools.map(pool=>`<div class="q-row"><div class="q-name">${iconFor(pool.tool)}<div><b>${escape(pools[pool.id] || pool.id)}</b>
          <span class="q-status ${escape(pool.status)}">${escape(reason(pool.status))}</span></div></div>
          ${windowCell(pool,'five_hour','stop_5h')}${windowCell(pool,'weekly','stop_weekly')}</div>`).join('')}
      </div>
      <p>${t('按平台返回的重置时间计算本周期平均消耗。派发时会重新查询额度。')}</p></section>
      ${usageTable(report.usage)}` : ''}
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
