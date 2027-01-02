**Original project [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [Overview and usage](https://github.com/HKUDS/AutoSwarm/blob/main/README.md) · [Installation](https://github.com/HKUDS/AutoSwarm/blob/main/README.md#install)

# AutoSwarm Roster

[简体中文](README.md)

## See every task on the canvas

**Canvas** on the **Assistant** page of Desk, the desktop app, draws conversations and their subtasks on one map, from left to right by start time. Lines show who assigned what and which task took over from another. Zoom, drag cards, filter by time, and click a card for its prompt and reply. [How to use the canvas](desktop/README.en.md#task-canvas)

![Three sample conversations: finished feedback sorting, a comparison view with a quota handoff, and eight page checks sharing one card](docs/assets/FunekoZ/canvas-en.png)

## Choose a model for each kind of task

Define custom roles for your subagents and assign a model to each role. For example, use GPT to write code and Gemini to write documentation and build web frontends.

Save the rules once and the lead can use your chosen model for future tasks of the same kind. Built-in roles cover **Lead**, **Routine tasks**, **Frontend & docs** and **Mechanical tasks**, and you can give any role backup models to use when the first choice runs low on quota.

![Routine tasks role in its default unchecked state with no candidate models yet](docs/assets/FunekoZ/roles-en.png)

Only **Lead** starts enabled, with **Same as lead** as its sole candidate. The other three roles start unchecked with no candidates. Select **Add candidate**, choose a model, check the role and save. [Enable external providers](desktop/README.en.md#connect-your-own-subscriptions) before using them.

Set all of this in **Subagent settings** in the Desk sidebar, where you can also edit “Ask me first” rules and preview assignments.

## Choose a worker by quota

The **Quota and usage** page in Desk shows subscription balances and seven days of local token usage. Choose **Quota limits** there to adjust when automatic assignment stops.

![Example subscription balances and seven days of sample token usage](docs/assets/FunekoZ/quota-en.png)

Assign a role to the current host or choose a model from [any of the 14 upstream CLIs](desktop/README.en.md#platform-support). The guide lists which tools report balances, usage and quota stops.

- Tied external candidates are ranked by weekly headroom. With 60% of the quota and 40% of the week left, a candidate has 20 percentage points of headroom. Monthly windows do not count toward weekly headroom.
- Set separate thresholds for five-hour, weekly and monthly windows where reported. Each defaults to 1%. A depleted balance or any reading below its threshold stops automatic dispatch.
- Automatic dispatch skips unknown or stale readings and metered accounts. The new CLIs still accept manual `run --agent` calls before enrollment.
- After enabling a role, run `autoswarm preview --role ordinary` to see the first choice, alternatives and reasons for skipping candidates. Previewing sends no task.

### Resume from a checkpoint

When a subagent runs out of quota, the next available model checks the files, plan and recent actions in the same workspace, then continues the unfinished work. If that model also runs out, the role’s priorities determine who takes over next. **There is no cap on handoffs. Each assignment skips every quota pool it has exhausted**. When all candidates are out of quota, the lead receives the original task and progress from each handoff and finishes the work itself.

The lead can also transfer work before it runs out. In Desk, open **Subagent settings** and select the lead. Choose **Let the lead decide**, **Ask me every time** or **Never transfer**. [See lead transfer settings](desktop/README.en.md#lead-transfer)

![Demo task showing Codex finishing the navigation check and Antigravity taking over the narrow-screen form check](docs/assets/FunekoZ/handoff-en.png)

Foreground `run --role` calls follow handoffs directly. For background calls, the parent checks for handoffs when it runs `wait`. Automatic handoff starts only when the CLI returns an explicit, native quota stop for the current turn—generic HTTP 429 errors and plain error text do not count, and not every CLI provides this signal. If instructions changed or permissions cannot be preserved, the lead must review progress first. Use `--no-auto-handoff` to disable automatic handoffs for a task.

## Install CLIs with one click

The bottom of **Quota and usage** lists platforms that aren’t installed or configured. Install any of the 14 upstream CLIs there with one click, using each vendor’s official install command. [Installation guide](desktop/README.en.md#install-clis)

![Not installed or not configured list on the Quota and usage page showing sample uninstalled, running, newly installed and installed-but-unconfigured CLIs](docs/assets/FunekoZ/install-en.png)

[New Desk controls and setup](desktop/README.en.md) · [Example role configuration](docs/examples/dispatch.json)

These features ship in the source on this repository’s `FunekoZ` branch. Use `https://github.com/FunekoZ/AutoSwarm.git` as the clone URL when following the upstream guide.

<!-- contributors:start -->
<!-- contributors:end -->
