import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { createInstaller, plain } = require('../electron/cli-install.cjs');
require('../electron/i18n.cjs').setLanguage('zh');

/** Stands in for `autoswarm desk install`: prints its name, then ends on its own or waits for stdin to close. */
const fixture = `
const [name, code] = process.argv.slice(1);
process.stderr.write('installing ' + name + '\\n');
const end = cancelled => process.stdout.write(JSON.stringify({ ok: true, data: { provider: name, exit_code: Number(code), cancelled } }), () => process.exit());
if (name === 'slow') process.stdin.on('end', () => end(true)).resume();
else end(false);
`;
function setup({ found = true, code = 0 } = {}) {
  const started = [], history = [];
  const installer = createInstaller({
    start(provider) { started.push(provider); return spawn(process.execPath, ['-e', fixture, provider, String(code)], { stdio: ['pipe', 'pipe', 'pipe'] }); },
    verify: async () => found ? { available: true } : { available: false, command: ['codex'], error: 'needs Node.js 24' },
    changed(states) { history.push(structuredClone(states)); }
  });
  return { installer, started, history };
}
const until = async check => { for (let i = 0; i < 400 && !check(); i++) await new Promise(resolve => setTimeout(resolve, 25)); assert.ok(check()); };

test('a CLI that works after its install is installed, whatever its installer returned', async () => {
  const { installer, history } = setup({ code: 1 });
  await installer.install('codex');
  assert.equal(installer.states().codex.state, 'installed');
  assert.equal(installer.states().codex.output, 'installing codex\n');
  const order = history.map(states => states.codex?.state).filter((state, i, all) => state && state !== all[i - 1]);
  assert.deepEqual(order, ['queued', 'running', 'verifying', 'installed']);
});

test('a CLI that does not run after its install is a failure that keeps the output and the reason', async () => {
  for (const [code, message] of [[1, /退出代码 1/], [0, /没有找到能运行的 CLI/]]) {
    const { installer } = setup({ found: false, code });
    await installer.install('codex');
    const { state, output, message: shown } = installer.states().codex;
    assert.equal(state, 'failed');
    assert.match(shown, message); assert.match(shown, /needs Node\.js 24/);
    assert.match(output, /installing codex/);
  }
});

test('installs run one at a time and a queued or running one can be cancelled', async () => {
  const { installer, started } = setup();
  const done = installer.install('slow');
  installer.install('grok'); installer.install('kimi'); installer.install('slow');
  await until(() => installer.states().slow?.output);
  assert.deepEqual(started, ['slow']);
  assert.equal(installer.states().grok.state, 'queued');
  installer.cancel('grok');
  installer.cancel('slow');
  await done;
  assert.deepEqual(started, ['slow', 'kimi']);
  assert.deepEqual(Object.keys(installer.states()), ['kimi']);
});

test('terminal output is shown as plain text, with each progress line once', () => {
  assert.equal(plain('\x1b[32mok\x1b[0m\r\n 10%\r 50%\r100%\r\ndone'), 'ok\n100%\ndone');
  assert.equal(plain('\x1b]0;title\x07text'), 'text');
});
