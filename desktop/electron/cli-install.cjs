'use strict';
/**
 * Installs agents' CLIs from Desk, one at a time, with AutoSwarm's `desk install`: it runs the vendor's
 * own command, prints its output on stderr and its result on stdout, and stops when its stdin closes.
 */
const { t } = require('./i18n.cjs');

const OUTPUT_LIMIT = 20000, UPDATE_EVERY = 400;

/** Terminal output as plain text: no colours or cursor moves, and a redrawn progress line once. */
const plain = text => text.replace(/\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])/g, '')
  .split('\n').map(line => line.replace(/\r+$/, '').split('\r').at(-1)).join('\n');

/**
 * start(provider) starts `desk install --agent <provider>` and returns the process.
 * verify(provider) looks for the CLI again in a refreshed environment: {available, command, error}.
 * changed(states) gets {provider: {state, output, message}} after every change, where state is
 * queued, running, verifying, installed or failed. A cancelled install leaves no entry.
 */
function createInstaller({ start, verify, changed }) {
  const states = {}, waiting = [];
  let child = null, busy = false;
  const set = (provider, value) => { states[provider] = { state: '', output: '', message: '', ...states[provider], ...value }; changed(states); };
  const remove = provider => { delete states[provider]; changed(states); };

  function execute(provider) {
    return new Promise((resolve, reject) => {
      child = start(provider);
      let result = '', output = '', timer = null;
      child.stdout.setEncoding('utf8'); child.stderr.setEncoding('utf8');
      child.stdin.on('error', () => {});
      child.stderr.on('data', chunk => {
        output = (output + chunk).slice(-OUTPUT_LIMIT);
        timer ||= setTimeout(() => { timer = null; set(provider, { output: plain(output) }); }, UPDATE_EVERY);
      });
      child.stdout.on('data', chunk => { result += chunk; });
      const finish = done => { clearTimeout(timer); timer = null; child?.stderr.removeAllListeners('data'); child = null; set(provider, { output: plain(output) }); done(); };
      child.on('error', error => finish(() => reject(error)));
      // Something an installer leaves running can hold stderr open; the result on stdout ends the install.
      child.stdout.on('end', () => finish(() => {
        try { const value = JSON.parse(result); value.ok ? resolve(value.data) : reject(Error(value.error?.message || t('AutoSwarm 操作失败'))); }
        catch { reject(Error(t('AutoSwarm 进程已退出'))); }
      }));
    });
  }

  async function run(provider) {
    set(provider, { state: 'running' });
    try {
      const { exit_code: code, cancelled } = await execute(provider);
      if (cancelled) return remove(provider);
      // What counts is whether the CLI now works, whatever its installer's exit code says.
      set(provider, { state: 'verifying' });
      const agent = await verify(provider);
      if (agent?.available) set(provider, { state: 'installed' });
      else set(provider, { state: 'failed', message: (code ? t('安装命令没有成功（退出代码 {code}）', { code }) : t('安装命令已结束，但没有找到能运行的 CLI'))
        + (agent?.command ? `\n${agent.error}` : '') });  // Found, but its version check failed.
    } catch (error) { set(provider, { state: 'failed', message: error.message }); }
  }

  /** Installers change the same PATH and package folders, so they run one after another. */
  async function install(provider) {
    if (['queued', 'running', 'verifying'].includes(states[provider]?.state)) return;
    remove(provider); set(provider, { state: 'queued' }); waiting.push(provider);
    if (busy) return;
    busy = true;
    try { while (waiting.length) await run(waiting.shift()); }
    finally { busy = false; }
  }

  function cancel(provider) {
    const at = waiting.indexOf(provider);
    if (at >= 0) { waiting.splice(at, 1); remove(provider); }
    else if (states[provider]?.state === 'running') child?.stdin.end();
  }

  return { install, cancel, states: () => states };
}

module.exports = { createInstaller, plain };
