**Original project [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [Original Desk guide](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.md) · [Build from source](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.md#getting-started)

# AutoSwarm · FunekoZ

[简体中文](README.zh-CN.md) · [Back to the fork overview](../README.md)

## Subagent settings

Open **Subagent settings** directly below **Quota and usage** in the sidebar. Start with Lead, Routine tasks, Frontend & docs and Mechanical tasks, or add your own roles.

- **Roles and models** — Choose a role and model for each subagent. Put selection criteria and exceptions in **When to use this role**. Keep steps, permissions and deliverables in **Instructions**, which the lead reads after choosing the role.
- **Ask me first** — Tell the lead which decisions need your input. Native permissions and billing approvals still apply separately.
- **Preview** — Save your rules and pick a role to see the first choice, alternatives and reasons for skipping candidates.

Built-in and newly added subagent roles try Codex `astra`, then Codex `sol`, then Antigravity `neon`, all at `xhigh` effort. Updates leave saved roles alone. Astra and Sol share Codex quota, so a quota stop there skips both.

Choose a provider and open the model field to search its list. Click a suggestion or use the arrow keys and Enter. Manual entry still works if the list is unavailable.

- **Latest in family** finds a case-insensitive fragment in Codex or Antigravity model IDs. For example, type `neo` or `NEO`, choose `neon` and set effort to `xhigh` to match `gemini-4-neon-xhigh`. The broader `gemini` matches several families. Matching versions are sorted by the text and numbers in their IDs.
- **Model ID** lets you search with a fragment and save the complete ID. Dispatch matches that full ID without regard to case. Antigravity IDs can include their own effort level.
- **Family alias** uses the [model aliases](https://code.claude.com/docs/en/model-config) provided and resolved by Claude Code.

Add or remove roles and candidate models, then drag the handle at the start of a row to reorder them. Priority numbers stay in place. For example, moving Gemini to the row marked 1 makes it a top choice. Keep at least one candidate per role.

Uncheck a role to pause assignments without losing its models or instructions. The lead stays enabled. **Restore defaults** on the roles tab removes custom roles and restores the built-in roles, models and instructions. Restore **Ask me first** and **Quota limits** separately on their own screens. Changes take effect when you select **Save changes**.

![The default Astra, Sol and Neon order with the Gemini family picker open](../docs/assets/personal/roles-en.png)

## Lead transfer

Select the lead under **Roles and models**. Choose what happens when the lead approaches a quota limit.

- **Let the lead decide** uses the remaining five-hour and weekly quotas, your limits and the work ahead.
- **Ask me every time** requires the lead to explain progress and name the proposed replacement before you approve. This is the default for existing configurations.
- **Never transfer** keeps the lead in its session. Workers can still hand off when they run out of quota.

![Example lead transfer setting and candidate models](../docs/assets/personal/lead-transfer-en.png)

The lead keeps its existing candidate order and fallback. Include a model on another quota pool. A transfer skips pools that have already handed off this task. A new session receives a brief with the remaining work. The original session stays available for results and approvals.

The lead runs `autoswarm lead-transfer` to preview quota and candidates before long tasks, between phases or when taking over from a worker. To transfer, it passes a brief covering goals, progress and constraints with `autoswarm lead-transfer --input BRIEF.md`. In **Ask me every time** mode, add `--confirmed CHOICE` only after the user approves that transfer. Use the preview’s `confirmation_choice` and ask again if the selection changes.

## Quota and usage

Open **Quota and usage** in the sidebar to compare balances, reset times and average usage rates for the current window. Gemini and Claude appear on separate Antigravity rows. Claude Code has its own entry. The seven-day token table uses local logs and marks partial reads. Only provider readings determine the subscription balance.

![Example subscription balances and seven days of sample token usage](../docs/assets/personal/quota-en.png)

Select **Quota limits** at the top right. For each pool, set the minimum remaining percentage for the five-hour and weekly windows. Automatic assignments stop when either reported balance falls below its limit. Saving here updates only the limits.

![Five-hour and weekly thresholds for each quota pool](../docs/assets/personal/limits-en.png)

## Handoff history

Desk groups the original assignment and its replacement in one subtask row. Expand it to inspect the quota stop, plan and file paths or return to the original task. Viewing history never starts a handoff. The landing-page A/B session in demo mode includes a [sample handoff](../docs/assets/personal/handoff-en.png).

## Connect your own subscriptions

The [example configuration](../docs/examples/dispatch.json) starts with external providers disabled. Until you enable them, the preview explains why candidates are skipped and work falls back to the lead.

1. Copy the example outside the repository. Under `tools`, set `enabled` to `true` for the installed providers you want to use (`codex`, `agy` or `claude`). Set `billing` to `"plan"` only for a confirmed subscription. Claude Code also requires a [quota reading](#claude-code-quota-readings).
2. Set `roles[].models` to model IDs or families available through each CLI. Automatic handoff requires another external candidate for the role with sufficient quota and compatible permissions.
3. Run `autoswarm config --import-dispatch PATH` to import your copy. Use the same `AUTOSWARM_HOME` for the CLI, Skill and Desk. Merge any local changes before reimporting because imports update existing rules.

Run `npm start -- --quota` from this branch’s `desktop` directory to open the quota page. Set `AUTOSWARM_DESK_MANAGE_SKILLS=0` to skip automatic Skill installation and updates.

### Claude Code quota readings

For a Claude Code subscription, have your [statusLine script](https://code.claude.com/docs/en/statusline) save a JSON object with the top-level `rate_limits` field. Keep only `used_percentage` and `resets_at` under `five_hour` and `seven_day`. No conversation content is needed. AutoSwarm leaves Claude Code settings untouched.

The default file is `autoswarm-statusline.json` in the Claude Code configuration directory (`CLAUDE_CONFIG_DIR` or `~/.claude`). To reuse an existing file, set `AUTOSWARM_CLAUDE_QUOTA_FILE` to its absolute path for both Desk and the CLI. With this override, only the specified file is read. Automatic dispatch skips this account if the file is missing, older than ten minutes or contains no valid quota window.
