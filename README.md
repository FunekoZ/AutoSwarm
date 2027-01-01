**Original project [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [Overview and usage](https://github.com/HKUDS/AutoSwarm/blob/main/README.md) · [Installation](https://github.com/HKUDS/AutoSwarm/blob/main/README.md#install)

# AutoSwarm · FunekoZ

[简体中文](README.zh-CN.md)

## Choose a model for each kind of task

Define custom roles for your subagents and assign a model to each role. For example, use GPT to write code and Gemini to write documentation and build web frontends.

Save the rules once and the lead can use your chosen model for future tasks of the same kind. You can also give a role backup models to use when the first choice runs low on quota.

![The default Astra, Sol and Neon order with the Gemini family picker open](docs/assets/personal/roles-en.png)

Subagents try **Astra → Sol → Neon** by default, all at `xhigh` effort. Type `neo` in the picker to find Neon, regardless of case. [Enable your providers](desktop/README.md#connect-your-own-subscriptions) before dispatching to them.

## Choose a worker by quota

Set model priorities, reasoning effort and a fallback for each role. Candidates can use the lead’s own host, Codex, Claude Code or Antigravity.

- Tied external candidates are ranked by weekly headroom. With 60% of the quota and 40% of the week left, a candidate has 20 percentage points of headroom.
- Set separate limits for five-hour and weekly windows. Automatic dispatch skips candidates below either reported limit, metered accounts and candidates with stale or unknown quota.
- Run `autoswarm preview --role ordinary` to see the first choice, alternatives and reasons for skipping candidates. Previewing sends no task.

## Resume from a checkpoint

When a subagent runs out of quota, the next available model checks the files, plan and recent actions in the same workspace, then continues the unfinished work. If that model also runs out, the role’s priorities determine who takes over next. **There is no cap on handoffs. Each assignment skips every quota pool it has exhausted.** When all candidates are out of quota, the lead receives the original task and progress from each handoff and finishes the work itself.

The lead can also transfer work before it runs out. In Desk, open **Subagent settings** and select the lead. Choose **Let the lead decide**, **Ask me every time** or **Never transfer**. [See lead transfer settings](desktop/README.md#lead-transfer)

![Demo task showing Codex finishing the navigation check and Antigravity taking over the narrow-screen form check](docs/assets/personal/handoff-en.png)

Foreground `run --role` calls follow handoffs directly. For background calls, the parent checks for handoffs when it runs `wait`. Codex, Claude Code or Antigravity must report an explicit quota stop. If instructions changed or permissions cannot be preserved, the lead must review progress first. Use `--no-auto-handoff` to disable automatic handoffs for a task.

## Manage dispatch in Desk

Open **Subagent settings** in the sidebar to customize roles, choose models, edit “Ask me first” rules and preview assignments. The **Quota and usage** page above it shows subscription balances and seven days of local usage. Choose **Quota limits** there to adjust when automatic assignment stops.

[New Desk controls and setup](desktop/README.md) · [Example role configuration](docs/examples/dispatch.json)

These features ship in the source on this repository’s `personal` branch. Use `https://github.com/FunekoZ/AutoSwarm.git` as the clone URL when following the upstream guide.

<!-- contributors:start -->
<!-- contributors:end -->
