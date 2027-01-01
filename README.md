<div align="center">

<h1><a href="https://github.com/HKUDS/AutoSwarm"><img src="docs/assets/autoswarm/AutoSwarm-logo.png" width="44" height="44" align="absmiddle" alt=""> HKUDS/AutoSwarm</a></h1>

**[Original AutoSwarm project](https://github.com/HKUDS/AutoSwarm)** · [Official releases](https://github.com/HKUDS/AutoSwarm/releases) · [Research paper](https://arxiv.org/abs/2610.33048)

[Zhonghang Li](https://github.com/LZH-YS1998) and [Zongwei Li](https://github.com/Zongwei9888) maintain the original project. The multi-agent runtime, messaging, approvals and desktop workspace come from HKUDS and the AutoSwarm contributors.

</div>

## AutoSwarm · FunekoZ

This unofficial community fork builds on the original CLI, Skill and Desk with role-based dispatch, subscription quota checks and checkpoint handoffs.

[简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [Desktop](#desktop) · [Eight role guides](src/autoswarm/assets/references/roles.md)

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3674A7?logo=python&logoColor=white)](pyproject.toml)
[![Desk from source](https://img.shields.io/badge/Desk-Build_from_source-4176E6?logo=electron&logoColor=white)](desktop/README.md)
[![MIT License](https://img.shields.io/badge/License-MIT-238636)](LICENSE)

Codex has finished checking the navigation and edited `landing.css`. Then its subscription quota runs out. **Who checks the form on a narrow screen?**

This fork can hand the same assignment to another eligible agent. The new session gets the original request, a checkpoint and the same working directory. It checks the files before picking up the remaining steps. You can inspect both calls from one row in Desk.

<p align="center"><img src="docs/assets/personal/handoff-en.png" width="850" alt="Desk demo showing Codex handing a mobile layout check to Antigravity, with completed and pending steps"></p>

<p align="center"><sub>Desk demo · Sample task and checkpoint · Automatic handoff requires an eligible replacement.</sub></p>

The official installers ship the original Desk. To try this fork, follow the source installation steps below.

## ✨ What changes in everyday use?

| You want to… | How this fork helps |
| --- | --- |
| Give the right agent a job | Choose a role once. Rank candidates by priority and available subscription quota. Preview the winner and why others were skipped. |
| Keep instructions focused | The lead sees eight short selection rules. A worker gets its own detailed guide and assignment. Edit either without maintaining a second prompt list. |
| Use more than one subscription | Set separate limits for five-hour and weekly windows. Compare weekly headroom between tied external candidates. Keep metered accounts out of automatic dispatch. |
| Continue after a quota stop | On a confirmed quota stop, eligible tasks can switch once. If the assignment has changed or permissions cannot be preserved, the checkpoint stays available for review. |

## Quick start

You need Git and Python 3.10+. Start in a new directory. The [example configuration](docs/examples/dispatch.json) keeps all external providers disabled. **The first preview sends no task and needs no provider login.**

```sh
git clone --branch personal --single-branch https://github.com/FunekoZ/AutoSwarm.git
cd AutoSwarm
```

**Windows · PowerShell**

```powershell
python -m venv .venv
$env:AUTOSWARM_HOME = "$HOME/.autoswarm-personal"
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m autoswarm config --import-dispatch docs/examples/dispatch.json
.\.venv\Scripts\python.exe -m autoswarm preview --role ordinary
```

**macOS / Linux · shell**

```sh
python3 -m venv .venv
export AUTOSWARM_HOME="$HOME/.autoswarm-personal"
.venv/bin/python -m pip install .
.venv/bin/python -m autoswarm config --import-dispatch docs/examples/dispatch.json
.venv/bin/python -m autoswarm preview --role ordinary
```

Look for `"decision": "lead"` and `"fallback": false`. Codex is listed as `disabled`. The example deliberately selects the lead’s own host. With this result, `run` returns instructions for the host to use with its native worker mechanism. This choice does not start an external worker.

Keep using the same `AUTOSWARM_HOME` for Desk, the CLI and Skill. Set it again in a new terminal. **Importing again replaces dispatch rules**, so merge edits before reimporting. The commands below use `autoswarm` from the activated virtual environment. You can also use the Python module invocation above.

<a id="personal-desk"></a>

## Desktop

From the repository root, use Node.js 22.12+ and the same terminal as above. The following launch skips automatic Skill installation and updates.

```powershell
# PowerShell
$env:AUTOSWARM_DESK_MANAGE_SKILLS = "0"
$env:AUTOSWARM_DESK_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
cd desktop
npm ci
npm start -- --quota
```

<details>
<summary>macOS launch command</summary>

```sh
export AUTOSWARM_DESK_MANAGE_SKILLS=0
export AUTOSWARM_DESK_PYTHON="$PWD/.venv/bin/python"
cd desktop
npm ci
npm start -- --quota
```

</details>

### See which subscription has room

Open **Quota and usage** to see balances, resets and average consumption per window. Antigravity reports Gemini and third-party models in separate pools. The seven-day table counts tokens in local logs. Partial reads are labeled and the daily average is omitted. Token counts never determine your subscription balance.

<p align="center"><img src="docs/assets/personal/quota-en.png" width="820" alt="Sample five-hour and weekly balances above a separate seven-day local token table"></p>
<p align="center"><sub>Illustrative balances and token counts in the real Desk interface.</sub></p>

### Decide who takes each assignment

Open **Settings → Auto dispatch**. Set the selection rule, candidate models, priority, reasoning effort and fallback for each role. The **Ask me first** text goes to the lead. Native approvals and billing checks still apply separately.

<p align="center"><img src="docs/assets/personal/roles-en.png" width="850" alt="General work settings with Codex first, a same-host candidate second, and the Preview tab"></p>
<p align="center"><sub>Example configuration. The bundled role guides and starter text are in Chinese. You can edit them in Desk.</sub></p>

The [eight role guides](src/autoswarm/assets/references/roles.md) cover the lead, planner, deputy, secretary, design and writing, complex work, general work and repetitive work. For example, the deputy independently challenges a judgment when a counterexample could change the decision. The secretary tracks dependencies and handoffs across workers. Each has its own instructions.

## From preview to a real task

1. Copy [dispatch.json](docs/examples/dispatch.json) outside the checkout. In the copy, set `tools.<id>.enabled` to `true` for an installed CLI. Use `codex`, `agy` (Antigravity) or `claude` (Claude Code). Set `billing` to `"plan"` **only for a confirmed subscription**. Claude Code also needs a valid statusLine reading.
2. Choose an actual model ID or a family available in that CLI. Replace the illustrative candidates under `roles[].models`. For automatic handoff, the role needs another eligible external candidate that can preserve the original permissions. Only allow providers you trust with the assignment and checkpoint.
3. Import the edited file with `autoswarm config --import-dispatch PATH`. Provider switches and billing mode are set in JSON. Edit role rules and limits in Desk, save, then preview.

```sh
autoswarm roles --summary
autoswarm roles --role deputy
autoswarm preview --role ordinary
```

Lower priority numbers go first. Tied external candidates are sorted by **weekly quota remaining minus the fraction of the week left**, in percentage points. Same-host entries retain their positions. A balance below either configured limit, a stale or missing reading, or metered billing excludes a candidate from automatic use.

To start a real task, prepare `task.txt` and run `autoswarm run --role ordinary --input task.txt` in the project directory. An `external` choice sends work to the selected CLI and can consume quota. An `ask` decision requires your input.

### What a checkpoint preserves

A first `run --role` delegated to Codex or Claude Code can hand off **once** on a confirmed native quota event. The foreground command follows the replacement. For background work, the parent’s normal `wait` triggers the check. With `wait --any`, follow the new `call_id` in `handoff_started`.

The checkpoint contains available plan steps, recent operation states and file paths. A fresh session checks the working tree. It does not inherit the full native conversation. Ordinary HTTP 429 responses, login errors and model-written text do not trigger a handoff.

Use `--no-auto-handoff` to require review, `autoswarm handoff CALL_ID` to inspect a checkpoint, or `wait --peek` to observe without dispatching. Named calls, resumed sessions and native parent notifications do not automatically switch providers.

**Try the demo** in Desk settings. Open the landing-page A/B session and expand its subtask. Demo mode uses sample data and does not load your dispatch settings or query quotas.

## 🧰 Integration and project notes

- [Desktop guide](desktop/README.md) · [Architecture](docs/architecture.md) · [Setup and recovery](src/autoswarm/assets/references/setup.md)
- [Agent capabilities and data access](src/autoswarm/assets/references/agent-capabilities.md) · [Communication](src/autoswarm/assets/references/communication.md) · [Approvals and questions](src/autoswarm/assets/references/interactions.md)
- [Contributing and local checks](CONTRIBUTING.md) · [License](LICENSE) · [Original project](https://github.com/HKUDS/AutoSwarm)

<details>
<summary>Use this fork as a Skill or update an existing installation</summary>

After installing the package, run `autoswarm setup --host codex` from the same environment, replacing `codex` with the intended host. This installs the Skill and its runtime. Use `--skill-dir PATH` for a separate copy and follow the returned host instructions. A host must support local command execution. Run `autoswarm agents` to check CLI discovery. A live `doctor --probe` consumes model calls.

To update, collect active tasks, preserve local edits, then run `git pull --ff-only` on `personal`. Reinstall the package from this checkout and run setup again from the updated environment, keeping the original data directory and host paths. Rebuild Desk if you use it.

</details>

<details>
<summary>Supported agents and automatic routing</summary>

You can target the following agents by name through AutoSwarm. This fork routes roles to the current host, Codex, Claude Code and Antigravity. Only a confirmed quota stop from Codex or Claude Code can trigger automatic handoff. See [provider capabilities](src/autoswarm/assets/references/agent-capabilities.md).

<table width="100%">
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/codex.svg" width="48" height="48" alt=""><br><strong>Codex</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/claude-code.svg" width="48" height="48" alt=""><br><strong>Claude Code</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/opencode.svg" width="48" height="48" alt=""><br><strong>OpenCode</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/cursor.svg" width="48" height="48" alt=""><br><strong>Cursor</strong></p></td>
  </tr>
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/copilot.svg" width="48" height="48" alt=""><br><strong>GitHub Copilot CLI</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/muse.svg" width="48" height="48" alt=""><br><strong>Meta Muse Code</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/codebuddy.svg" width="48" height="48" alt=""><br><strong>CodeBuddy</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/hermes.svg" width="48" height="48" alt=""><br><strong>Hermes</strong></p></td>
  </tr>
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/nanobot.png" width="48" height="48" alt=""><br><strong>Nanobot</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/dsh.svg" width="48" height="48" alt=""><br><strong>DeepSeek Harness</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/grok.svg" width="48" height="48" alt=""><br><strong>Grok Build</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/kimi.png" width="48" height="48" alt="Kimi Code logo"><br><strong>Kimi Code</strong></p></td>
  </tr>
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/jiuwen.svg" width="48" height="48" alt=""><br><strong>WorkSwarm</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/antigravity.svg" width="48" height="48" alt=""><br><strong>Antigravity</strong></p></td>
  </tr>
</table>

</details>

## 🙏 Acknowledgments

Thank you to the maintainers and contributors of [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm). [FunekoZ](https://github.com/FunekoZ) maintains this fork. The original [MIT license and copyright notice](LICENSE) are preserved.

<details>
<summary>Upstream contributors and paper citation</summary>

<!-- contributors:start -->
<p>
<a href="https://github.com/chaohuang-ai" title="chaohuang-ai"><img src="https://avatars.githubusercontent.com/u/204865953?v=4&amp;s=48" width="48" height="48" alt="chaohuang-ai"></a>
<a href="https://github.com/cgycorey" title="cgycorey"><img src="https://avatars.githubusercontent.com/u/4724788?v=4&amp;s=48" width="48" height="48" alt="cgycorey"></a>
<a href="https://github.com/CatJuly" title="CatJuly"><img src="https://avatars.githubusercontent.com/u/83827003?v=4&amp;s=48" width="48" height="48" alt="CatJuly"></a>
<a href="https://github.com/candledragle" title="candledragle"><img src="https://avatars.githubusercontent.com/u/8554586?v=4&amp;s=48" width="48" height="48" alt="candledragle"></a>
<a href="https://github.com/pengpengyi92" title="pengpengyi92"><img src="https://avatars.githubusercontent.com/u/74917296?v=4&amp;s=48" width="48" height="48" alt="pengpengyi92"></a>
<a href="https://github.com/XuanTuWang" title="XuanTuWang"><img src="https://avatars.githubusercontent.com/u/147527217?v=4&amp;s=48" width="48" height="48" alt="XuanTuWang"></a>
<a href="https://github.com/amrsorne" title="amrsorne"><img src="https://avatars.githubusercontent.com/u/17487127?v=4&amp;s=48" width="48" height="48" alt="amrsorne"></a>
<a href="https://github.com/elsahafy" title="elsahafy"><img src="https://avatars.githubusercontent.com/u/90521032?v=4&amp;s=48" width="48" height="48" alt="elsahafy"></a>
<a href="https://github.com/RamanJamal1" title="RamanJamal1"><img src="https://avatars.githubusercontent.com/u/190144430?v=4&amp;s=48" width="48" height="48" alt="RamanJamal1"></a>
<a href="https://github.com/Zjt127128" title="Zjt127128"><img src="https://avatars.githubusercontent.com/u/77872034?v=4&amp;s=48" width="48" height="48" alt="Zjt127128"></a>
</p>
<!-- contributors:end -->

[AutoSwarm: Automating Agent Swarms](https://arxiv.org/abs/2610.33048)

```bibtex
@misc{li2026autoswarm,
      title={AutoSwarm: Automating Agent Swarms},
      author={Zhonghang Li and Zongwei Li and Chao Huang},
      year={2026},
      eprint={2610.33048}
}
```

</details>
