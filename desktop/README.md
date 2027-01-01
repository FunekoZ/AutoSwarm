**Original project [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [Original Desk guide](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.md) · [Build from source](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.md#getting-started)

# AutoSwarm · FunekoZ

[简体中文](README.zh-CN.md) · [Back to the fork overview](../README.md)

## Settings → Auto dispatch

- **Roles and models** — Edit when the lead should use a role or open Instructions to change only that worker’s duties. The secretary has separate preferences for same-host coordination and group dispatch.
- **Ask me first** — Tell the lead which decisions need your input. Native permissions and billing approvals still apply separately.
- **Quota limits** — Set a minimum remaining percentage for each pool’s five-hour and weekly windows.
- **Preview** — Save your rules and pick a role to see the first choice, alternatives and reasons for skipping candidates.

![General work with a Codex candidate and a same-host fallback in an example configuration](../docs/assets/personal/roles-en.png)

## Quota and usage

Open **Quota and usage** in the sidebar to compare balances, reset times and average usage rates for the current window. Antigravity’s Gemini and third-party models have separate pools. The seven-day token table uses local logs and marks partial reads. Only provider readings determine the subscription balance.

![Example subscription balances and seven days of sample token usage](../docs/assets/personal/quota-en.png)

## Handoff history

Desk groups the original assignment and its replacement in one subtask row. Expand it to inspect the quota stop, plan and file paths or return to the original task. Viewing history never starts a handoff. The landing-page A/B session in demo mode includes a [sample handoff](../docs/assets/personal/handoff-en.png).

## Connect your own subscriptions

The [example configuration](../docs/examples/dispatch.json) starts with external providers disabled. The preview for general work selects the lead’s own host, which handles local delegation.

1. Copy the example outside the repository. Under `tools`, set `enabled` to `true` for the installed providers you want to use (`codex`, `agy` or `claude`). Set `billing` to `"plan"` only for a confirmed subscription. Claude Code also requires a valid statusLine reading.
2. Set `roles[].models` to model IDs or families available through each CLI. Automatic handoff requires another external candidate for the role with sufficient quota and compatible permissions.
3. Run `autoswarm config --import-dispatch PATH` to import your copy. Use the same `AUTOSWARM_HOME` for the CLI, Skill and Desk. Merge any local changes before reimporting because imports update existing rules.

Run `npm start -- --quota` from this branch’s `desktop` directory to open the quota page. Set `AUTOSWARM_DESK_MANAGE_SKILLS=0` to skip automatic Skill installation and updates.
