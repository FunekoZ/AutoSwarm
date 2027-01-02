import { icon } from './icons.mjs';
import { t } from './i18n.mjs';
import { providers, logoFile } from './model.mjs';
import { escape } from './personal.mjs';

const NODE_DOWNLOAD_URL = 'https://nodejs.org/en/download';
const HTTP_URL = /^https?:\/\//i;
const logo = provider => `<img alt="" class="provider-logo" src="../assets/agents/${logoFile(provider)}">`;

function providerOrder(installers) {
  const keys = installers ? Object.keys(installers) : Object.keys(providers);
  const known = Object.keys(providers).filter(id => keys.includes(id));
  const extra = keys.filter(id => !Object.hasOwn(providers, id));
  return [...known, ...extra];
}

function guideLink(url, name) {
  if (!HTTP_URL.test(String(url || ''))) return '';
  return `<a class="install-guide" href="${escape(url)}" data-external aria-label="${escape(t('{agent} 官方说明', { agent: name }))}">${t('官方说明')}${icon('external')}</a>`;
}

function rowControls(id, name, entry, state, ready) {
  const guide = guideLink(entry.guide, name);
  if (state === 'queued') {
    return `<span class="install-status is-queued" role="status">${t('排队中')}</span>${guide}<button type="button" class="small-button" data-install-action="cancel" aria-label="${escape(t('取消安装 {agent}', { agent: name }))}">${t('取消')}</button>`;
  }
  if (state === 'running') {
    return `<span class="install-status is-running" role="status"><i class="state-dot" aria-hidden="true"></i>${t('正在安装…')}</span>${guide}<button type="button" class="small-button stop-text" data-install-action="cancel" aria-label="${escape(t('取消安装 {agent}', { agent: name }))}">${t('取消')}</button>`;
  }
  if (state === 'verifying') {
    return `<span class="install-status is-running" role="status"><i class="state-dot" aria-hidden="true"></i>${t('正在检查…')}</span>${guide}`;
  }
  if (state === 'installed') {
    return `<span class="install-status is-installed" role="status">${icon('check')}${t('已安装')}</span>${guide}`;
  }
  if (state === 'failed') {
    return `${guide}<button type="button" class="small-button" data-install-action="start" aria-label="${escape(t('重试安装 {agent}', { agent: name }))}" ${!ready || entry.needs ? 'disabled' : ''}>${t('重试')}</button>`;
  }
  return `<span class="install-status">${t('未安装')}</span>${guide}<button type="button" class="small-button" data-install-action="start" aria-label="${escape(t('安装 {agent}', { agent: name }))}" ${!ready || entry.needs ? 'disabled' : ''}>${t('安装')}</button>`;
}

function platformIdentity(id, name, version, notes) {
  const notesHtml = notes?.length ? `<div class="install-notes">${notes.join('')}</div>` : '';
  return `<div class="install-name">${logo(id)}<div class="install-identity"><div class="install-title"><b>${escape(name)}</b>${version ? `<span class="install-version">${escape(version)}</span>` : ''}</div>${notesHtml}</div></div>`;
}

function installRow(id, entry, statusEntry, avail, ready, notes) {
  const name = providers[id] || id;
  const state = statusEntry?.state || '';
  const output = statusEntry?.output || '';
  const message = statusEntry?.message || '';
  const version = state === 'installed' && avail?.version ? avail.version : '';
  const firstRun = entry.first_run || id;
  const commandBlock = state === 'installed' ? '' : `<div class="install-cmd"><code>${escape(entry.command || '')}</code><button type="button" class="action-icon" data-copy-text="${escape(entry.command || '')}" title="${t('复制')}" aria-label="${escape(t('复制 {agent} 安装命令', { agent: name }))}">${icon('copy')}</button></div>`;
  const needsBlock = entry.needs && state !== 'installed'
    ? `<p class="install-needs" role="status">${icon('alert')}<span>${escape(t('需要先安装 {name}', { name: entry.needs }))}</span>${/node/i.test(entry.needs) ? `<a href="${NODE_DOWNLOAD_URL}" data-external>${t('下载 Node.js')}${icon('external')}</a>` : ''}</p>`
    : '';
  let stateBody = '';
  if (state === 'running') {
    stateBody = `<pre class="install-output" data-install-output="${escape(id)}" data-empty="${escape(t('等待输出…'))}" tabindex="0">${escape(output)}</pre>`;
  } else if (state === 'verifying' && output) {
    stateBody = `<pre class="install-output" data-install-output="${escape(id)}" tabindex="0">${escape(output)}</pre>`;
  } else if (state === 'failed') {
    stateBody = `<div class="install-error" role="alert">${escape(message || t('安装失败'))}</div>`
      + (output ? `<details class="install-log" data-key="install-log-${escape(id)}"><summary>${icon('chevron')}<span>${t('查看完整输出')}</span></summary><pre class="install-output" data-install-output="${escape(id)}" tabindex="0">${escape(output)}</pre></details>` : '');
  } else if (state === 'installed') {
    const doneText = t('安装完成。首次使用前，在终端运行 {command}，登录或完成配置。', { command: `<code>${escape(firstRun)}</code>` });
    stateBody = `<div class="install-done" role="status"><span>${doneText}</span><button type="button" class="action-icon" data-copy-text="${escape(firstRun)}" title="${t('复制')}" aria-label="${escape(t('复制 {agent} 启动命令', { agent: name }))}">${icon('copy')}</button></div>`;
  }
  return `<div class="install-row" data-platform="${escape(id)}" data-install="${escape(id)}" data-state="${escape(state)}">
    <div class="install-head">
      ${platformIdentity(id, name, version, notes)}
      <div class="install-controls">${rowControls(id, name, entry, state, ready)}</div>
    </div>
    ${commandBlock}${needsBlock}${stateBody}
  </div>`;
}

function unconfiguredRow(id, avail, notes) {
  const name = providers[id] || id;
  return `<div class="install-row is-compact" data-platform="${escape(id)}">
    <div class="install-head">
      ${platformIdentity(id, name, avail?.version || '', notes)}
      <div class="install-controls"><span class="install-status">${t('未配置')}</span></div>
    </div>
  </div>`;
}

export function installSection({ installers = null, states = {}, loading = false, refreshing = false, error = '' } = {}, available = null, ready = false, platformInfo = null) {
  const ordered = installers ? providerOrder(installers) : [];
  const installedCount = available ? ordered.filter(id => available[id]?.available).length : 0;
  const statusText = !ready ? ''
    : refreshing ? t('正在重新检测本机 CLI…')
    : available == null ? t('正在检测本机已安装的 CLI…')
    : loading && !installers ? t('正在读取安装命令…')
    : installers ? t('已安装 {installed}/{total}', { installed: installedCount, total: ordered.length }) : '';
  const head = `<div class="install-section-head">
    <h2 id="installs-title">${t('未安装或未配置的平台')}${statusText ? ` <small role="status">${escape(statusText)}</small>` : ''}</h2>
    <button type="button" class="small-button" data-action="installs-refresh" ${!ready || loading || refreshing ? 'disabled' : ''}>${icon('reload')}${t('重新检测')}</button>
  </div>`;
  const intro = `<p class="install-intro">${t('没安装的平台，点「安装」会在本机运行所列的官方命令，一次装一个，其余排队。已安装但未配置的平台不参与自动派发。')}</p>`;
  let body = '';
  if (ready && available == null) {
    body = `<p class="q-empty-state" role="status">${t('正在检测本机已安装的 CLI…')}</p>`;
  } else if (installers && available != null) {
    const notes = platformInfo?.notes || {};
    // Uninstalled platforms and rows active/completed in this Desk run stay first in fixed order.
    const installRows = ordered.filter(id => !available[id]?.available || !!states[id]?.state);
    const unconfiguredRows = platformInfo
      ? ordered.filter(id => available[id]?.available && !states[id]?.state && platformInfo.inactive.has(id))
      : [];
    if (installRows.length || unconfiguredRows.length) {
      body = `<div class="install-list">${installRows.map(id => installRow(id, installers[id], states[id], available[id], ready, notes[id])).join('')}${unconfiguredRows.map(id => unconfiguredRow(id, available[id], notes[id])).join('')}</div>`;
    } else if (platformInfo) {
      body = `<p class="q-empty-state">${t('支持的平台都已安装并配置。')}</p>`;
    }
  }
  return `<section class="install-section" id="quota-installs" tabindex="-1" aria-labelledby="installs-title">${head}${intro}${error ? `<p class="q-error" role="alert">${escape(error)}</p>` : ''}${body}</section>`;
}

const isPinnedBottom = el => el.scrollHeight - el.scrollTop - el.clientHeight <= 8;

function captureFocus(root) {
  const el = document.activeElement;
  if (!el || !root.contains(el)) return null;
  if (el.id === 'quota-installs') return { selector: '#quota-installs' };
  if (el.matches('aside [data-action]')) return { selector: `aside [data-action="${CSS.escape(el.dataset.action)}"]` };
  if (el.matches('.q-actions [data-action]')) return { selector: `.q-actions [data-action="${CSS.escape(el.dataset.action)}"]` };
  if (el.matches('[data-action="installs-refresh"]')) return { selector: '[data-action="installs-refresh"]' };
  const row = el.closest('[data-install]');
  if (!row) return null;
  const provider = row.dataset.install;
  if (el.matches('[data-install-action]')) return { provider, kind: 'action', action: el.dataset.installAction };
  if (el.matches('[data-copy-text]')) return { provider, kind: 'copy' };
  if (el.matches('a.install-guide')) return { provider, kind: 'guide' };
  if (el.matches('.install-needs a[data-external]')) return { provider, kind: 'needs-link' };
  if (el.closest('details.install-log > summary')) return { provider, kind: 'log-summary' };
  if (el.matches('.install-output')) return { provider, kind: 'output' };
  return null;
}

/** Snapshot scroll positions and keyboard focus before a full DOM render of the quota page. */
export function captureInstallView(root) {
  const outputs = new Map();
  for (const el of root.querySelectorAll('.install-output[data-install-output]')) {
    outputs.set(el.dataset.installOutput, { atBottom: isPinnedBottom(el), scrollTop: el.scrollTop });
  }
  // Quota results arrive above this section. Once in use, it stays put so a click can't land on another CLI.
  const section = root.querySelector('#quota-installs'), pane = section?.closest('.conversation-scroll');
  const inUse = pane && (pane.scrollTop > 0 || section.contains(document.activeElement)) && section.getBoundingClientRect().top < pane.getBoundingClientRect().bottom;
  return { outputs, focus: captureFocus(root), top: inUse ? section.getBoundingClientRect().top : null };
}

/** Restore the section's place, output auto-scroll (without stealing user upward scroll) and keyboard focus after render. */
export function restoreInstallView(root, saved) {
  if (!saved) return;
  const section = root.querySelector('#quota-installs');
  if (section && saved.top !== null) section.closest('.conversation-scroll').scrollTop += section.getBoundingClientRect().top - saved.top;
  for (const el of root.querySelectorAll('.install-output[data-install-output]')) {
    const prev = saved.outputs.get(el.dataset.installOutput);
    const running = el.closest('[data-install]')?.dataset.state === 'running';
    if (prev) el.scrollTop = running && prev.atBottom ? el.scrollHeight : prev.scrollTop;
    else if (running) el.scrollTop = el.scrollHeight;
  }
  const focus = saved.focus;
  if (!focus) return;
  let target = null;
  if (focus.selector) {
    target = root.querySelector(focus.selector);
  } else if (focus.provider) {
    const row = root.querySelector(`[data-install="${CSS.escape(focus.provider)}"]`);
    if (row) {
      if (focus.kind === 'action') target = row.querySelector(`[data-install-action="${CSS.escape(focus.action)}"]`) || row.querySelector('[data-install-action]');
      else if (focus.kind === 'copy') target = row.querySelector('[data-copy-text]');
      else if (focus.kind === 'guide') target = row.querySelector('a.install-guide');
      else if (focus.kind === 'needs-link') target = row.querySelector('.install-needs a[data-external]');
      else if (focus.kind === 'log-summary') target = row.querySelector('details.install-log > summary');
      else if (focus.kind === 'output') target = row.querySelector('.install-output');
    }
  }
  target?.focus({ preventScroll: true });
}

/** Update live running output in place when no row changed state; returns false if a full render is needed. */
export function patchInstallOutput(root, { states = {} } = {}) {
  if (!root.querySelector('.install-section')) return false;
  const rows = new Map([...root.querySelectorAll('[data-install]')].map(row => [row.dataset.install, row]));
  for (const [id, st] of Object.entries(states)) {
    if (st?.state && !rows.has(id)) return false;
  }
  for (const [id, row] of rows) {
    const next = states[id] || {};
    if ((row.dataset.state || '') !== (next.state || '')) return false;
  }
  for (const [id, row] of rows) {
    const next = states[id];
    if (!next || !['running', 'verifying', 'failed'].includes(next.state)) continue;
    const text = next.output || '';
    const el = row.querySelector('.install-output[data-install-output]');
    if (!el) {
      if (text) return false;
      continue;
    }
    if (el.textContent !== text) {
      const stick = next.state === 'running' && isPinnedBottom(el);
      el.textContent = text;
      if (stick) el.scrollTop = el.scrollHeight;
    }
  }
  return true;
}
