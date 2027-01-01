**Original project [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [Overview and usage](https://github.com/HKUDS/AutoSwarm/blob/main/README.md) · [Installation](https://github.com/HKUDS/AutoSwarm/blob/main/README.md#install)

# AutoSwarm · FunekoZ

[简体中文](README.zh-CN.md)

## Choose a model for each kind of task

Define custom roles for your subagents and assign a model to each role. For example, use GPT to write code and Gemini to write documentation and build web frontends.

Save the rules once and the lead can use your chosen model for future tasks of the same kind. You can also give a role backup models to use when the first choice runs low on quota.

![The UI and writing role uses Gemini first, with the lead’s host as a fallback](docs/assets/personal/roles-en.png)

## Choose a worker by quota

Set model priorities, reasoning effort and a fallback for each role. Candidates can use the lead’s own host, Codex, Claude Code or Antigravity.

- Tied external candidates are ranked by weekly headroom. With 60% of the quota and 40% of the week left, a candidate has 20 percentage points of headroom.
- Set separate limits for five-hour and weekly windows. Automatic dispatch skips candidates below either reported limit, metered accounts and candidates with stale or unknown quota.
- Run `autoswarm preview --role ordinary` to see the first choice, alternatives and reasons for skipping candidates. Previewing sends no task.

## Resume from a checkpoint

A first `run --role` assignment to Codex or Claude Code can switch workers once after a confirmed quota stop. The replacement starts a new session in the same directory. It checks the files against the original task, available plan steps and recent operation states before continuing. If instructions changed, permissions cannot be preserved or no replacement qualifies, the checkpoint stays available for review.

![Demo task showing Codex finishing the navigation check and Antigravity taking over the narrow-screen form check](docs/assets/personal/handoff-en.png)

Foreground calls follow the replacement. For background tasks, the parent’s normal `wait` triggers the check. Use `--no-auto-handoff` on the initial call to require manual review.

## Manage dispatch in Desk

Open **Subagent settings** in the sidebar to customize roles, choose models, edit “Ask me first” rules and preview assignments. The **Quota and usage** page above it shows subscription balances and seven days of local usage. Choose **Quota limits** there to adjust when automatic assignment stops.

[New Desk controls and setup](desktop/README.md) · [Example role configuration](docs/examples/dispatch.json)

These features ship in the source on this repository’s `personal` branch. Use `https://github.com/FunekoZ/AutoSwarm.git` as the clone URL when following the upstream guide.

<!-- contributors:start -->
<!-- contributors:end -->
