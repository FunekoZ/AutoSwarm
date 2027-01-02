**Original project [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [Original Desk guide](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.md) · [Build from source](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.md#getting-started)

# AutoSwarm Roster

[简体中文](README.md) · [Back to the overview](../README.en.md)

## Task canvas

**Canvas** follows **Chat** and **Trace** on the **Assistant** page. It lays out main conversations from left to right by start time, with subtasks to the right of the task that assigned them, so you can see what is running and who assigned what.

![Three sample conversations: finished feedback sorting, a comparison view with a quota handoff, and eight page checks sharing one card](../docs/assets/FunekoZ/canvas-en.png)

- **Filters**: show all or active tasks, over a range from 24 hours to 30 days. Click a date on the ruler to go to that day.
- **Lines**: same-provider assignments, cross-provider assignments, quota handoffs and agent messages each have their own style. Messages show for the selected task by default.
- **Groups**: six or more subtasks of one task, none with subtasks of its own, share one card. Click it to open them.
- **Moving the view**: scroll to zoom, Shift + scroll to move sideways, and drag an empty area, the middle button or Space + drag to pan.
- **Arranging**: drag a card, hold Shift to take its subtasks along, or drag a group by its title. Positions are saved on this computer; **Arrange** restores the automatic layout.
- **Inspecting**: click a card for its prompt, last reply, related tasks and messages. Double-click to open the session or task.
- **Keyboard**: arrow keys move between cards, Enter selects, `+` and `-` zoom, `0` fits everything, `L` goes to the latest work and `Esc` closes the details.

## Subagent settings

Open **Subagent settings** directly below **Quota and usage** in the sidebar. Start with Lead, Routine tasks, Frontend & docs and Mechanical tasks, or add your own roles.

- **Roles and models** — Choose a role and model for each subagent across any of the 14 supported CLIs or the lead’s host. Put selection criteria and exceptions in **When to use this role**. Keep steps, permissions and deliverables in **Instructions**, which the lead reads after choosing the role.
- **Ask me first** — Tell the lead which decisions need your input. Native permissions and billing approvals still apply separately.
- **Preview** — Save your rules and pick a role to see the first choice, alternatives and reasons for skipping candidates.

By default, **Lead** is enabled with **Same as lead** as its sole candidate, while **Routine tasks**, **Frontend & docs**, **Mechanical tasks** and newly added custom roles start unchecked with empty candidate lists. Updates leave saved configurations unchanged.

Newly added CLIs that are not yet listed under `tools` in your dispatch config can still be selected and saved in Desk. Automatic dispatch skips them as **Not configured** without blocking existing manual `autoswarm run --agent` commands.

Choose a platform and search its model catalog. Click a suggestion or use the arrow keys and Enter. When the list is empty, enter the full ID. Leave effort blank for the native default, except when matching an Antigravity family.

- **Latest in family** finds a case-insensitive fragment in native model IDs (for example on Codex or Antigravity). Type `neo` or `NEO`, choose `neon` and set effort to `xhigh` to match `gemini-4-neon-xhigh`. The broader `gemini` matches several families. Matching versions are sorted by the text and numbers in their IDs.
- **Model ID** is the default for the 11 additional tools. Search by fragment or type the complete ID. Preserve the provider prefix and original capitalization when typing an ID.
- **Family alias** uses the [model aliases](https://code.claude.com/docs/en/model-config) provided and resolved by Claude Code.

Select **Add candidate** to start a list at priority 1. Drag the handle at the start of a row to reorder roles or models. Priority numbers stay in place when a model moves.

Check a role and save to include it in dispatch. Each enabled role needs at least one candidate. Unchecking a role preserves its models and instructions. Removing its last candidate unchecks it automatically. **Lead** stays enabled and must keep at least one candidate.

On the roles tab, **Restore defaults** removes custom roles and resets the four built-in roles, including their checkboxes, candidates and instructions. Choose **Save changes** to apply the reset. Restore **Ask me first** and **Quota limits** separately on their own screens.

![Routine tasks role in its default unchecked state with no candidate models yet](../docs/assets/FunekoZ/roles-en.png)

## Lead transfer

Select the lead under **Roles and models**. Choose what happens when the lead approaches a quota limit.

- **Let the lead decide** uses the remaining five-hour, weekly and monthly quotas, your limits and the work ahead.
- **Ask me every time** requires the lead to explain progress and name the proposed replacement before you approve. This is the default for existing configurations.
- **Never transfer** keeps the lead in its session. Workers can still hand off when they run out of quota.

![Lead transfer setting with its default Same as lead candidate](../docs/assets/FunekoZ/lead-transfer-en.png)

To transfer work, add a model on another quota pool. Transfers follow the lead’s candidate order and fallback. They skip pools that have already handed off this task and any tools in the same `quota_group`. The new session receives a brief with the remaining work. The original session stays available for results and approvals.

The lead runs `autoswarm lead-transfer` to preview quota and candidates before long tasks, between phases or when taking over from a worker. If the current host cannot identify its subscription pool automatically (or to specify Antigravity’s `gemini` or `3p` pool), pass `--from-pool POOL` using any of the 15 pool names (`codex`, `gemini`, `3p`, `claude`, or any of the 11 new `tools` keys). To transfer, pass a brief covering goals, progress and constraints with `autoswarm lead-transfer --input BRIEF.md`. In **Ask me every time** mode, add `--confirmed CHOICE` only after the user approves that transfer. Use the preview’s `confirmation_choice` and ask again if the selection changes.

## Quota and usage

Open **Quota and usage** in the sidebar to compare balances, reset times and average usage rates for the current window. Gemini and Claude appear on separate Antigravity rows, Claude Code has its own entry, and a **Monthly** column appears when an active pool reports a monthly balance. Uninstalled CLIs and installed-but-unconfigured platforms with no local usage appear together in **Not installed or not configured** at the bottom of the page, along with their quota and usage source notes. Only subscription readings determine the remaining balance—seven-day token totals come from local logs and never substitute for subscription quota.

Each platform is checked separately, so a row updates as soon as its platform answers, without waiting for the slowest one. Until then it shows **Checking…** with the last reading and its time. If a check fails, the last reading stays and is marked **Stale**.

![Example subscription balances and seven days of sample token usage](../docs/assets/FunekoZ/quota-en.png)

Select **Quota limits** at the top right. Codex, Antigravity (Gemini / Claude) and Claude Code use `stop_5h` and `stop_weekly`, the 11 newly added CLIs add `stop_monthly`. Every threshold defaults to **1%**, and **0% remaining always stops automatic dispatch** even if a threshold is set to `0`. Automatic assignments stop when any reported window falls below its limit. Monthly balances do not factor into weekly headroom tie-breaking. Saving here updates only the limits.

![Five-hour, weekly and monthly thresholds for each quota pool](../docs/assets/FunekoZ/limits-en.png)

### Local usage sources

The usage table reads local logs and SQLite databases. Incomplete or capped scans show a partial result. A dash means no usable reading. Subscription probes run separately.

| Platform (`tools` key) | Local source | Notes and limits |
| --- | --- | --- |
| Codex (`codex`) | Session rollouts (`$CODEX_HOME/sessions`, `archived_sessions`) | Standard local log |
| Antigravity (`agy`) | Brain transcripts (`$GEMINI_HOME/antigravity*/brain`) | Standard local log |
| Claude Code (`claude`) | Project logs (`$CLAUDE_CONFIG_DIR/projects`) | Standard local log |
| OpenCode (`opencode`) | `opencode.db` and legacy `storage/message` JSON (`$XDG_DATA_HOME/opencode`) | Reads v1 and v2 layouts |
| Cursor (`cursor`) | None | No reliable native local token log, shown as **No reliable source** |
| Copilot CLI (`copilot`) | Session `events.jsonl` (`$COPILOT_HOME/session-state`) | Reads `session.usage_record` |
| Muse (`muse`) | `session.jsonl` under Muse session data folders | Includes subagent logs |
| CodeBuddy (`codebuddy`) | Project `.jsonl` logs (`$CODEBUDDY_CONFIG_DIR/projects`) | Includes subagent logs |
| Hermes (`hermes`) | `logs/agent.log*` (`$HERMES_HOME`) | **Partial data**—only API call log lines are available |
| Nanobot (`nanobot`) | `llm_usage.sqlite3` beside native config (`~/.nanobot`) | Skips estimated rows, marks partial when estimates exist |
| DeepSeek Harness (`dsh`) | `session*.jsonl` / `.zstd` (`$DSH_HOME/sessions`) | Reading `.zstd`-compressed logs requires Python 3.14 ([`compression.zstd`](https://docs.python.org/3.14/library/compression.zstd.html)) |
| Grok Build (`grok`) | `updates.jsonl` (`$GROK_HOME/sessions`) | Counts `turn_completed` usage, not context size |
| Kimi Code (`kimi`) | `wire.jsonl` (`$KIMI_CODE_HOME/sessions` and legacy `$KIMI_SHARE_DIR`) | Deduplicates step and usage records |
| JiuwenSwarm (`jiuwen`) | `history.jsonl` (`$JIUWENSWARM_DATA_DIR/agent/sessions`) | Reads `chat.usage_summary` |

## Handoff history

Desk groups the original assignment and its replacement in one subtask row. Expand it to inspect the quota stop, plan and file paths or return to the original task. Viewing history never starts a handoff. The landing-page A/B session in demo mode includes a [sample handoff](../docs/assets/FunekoZ/handoff-en.png).

Replacements must preserve the original permissions. A generic HTTP 429, a retry, cancellation or error text alone cannot trigger a handoff. In the table below, an ACP quota error means the current request returned `-32003` and the agent advertised quota support or supplied corroborating fields such as a pool or meter ID. Some versions never send this signal.

## Install CLIs

On the **Quota and usage** page, select **Install CLIs** in the top toolbar or scroll to the **Not installed or not configured** section at the bottom. This single list combines uninstalled CLIs with installed platforms that are not configured and have no local usage.

Each uninstalled CLI shows the exact official command that will run on this computer along with the vendor’s guide. Selecting **Install** runs one command at a time while others wait in queue. Queued or running installs can be cancelled. Desk checks installed CLIs again when an install finishes. Installed but unconfigured platforms show their version and status only and do not participate in automatic dispatch.

![Not installed or not configured list on the Quota and usage page showing sample uninstalled, running, newly installed and installed-but-unconfigured CLIs](../docs/assets/FunekoZ/install-en.png)

- **Node.js** — CodeBuddy (Node.js 18+), DeepSeek Harness (Node.js 24+) and OpenCode on Windows install through `npm`. If the required Node.js version is missing, the page disables installation and links to the Node.js download page.
- **uv** — Nanobot and JiuwenSwarm install through `uv`. When `uv` is missing, the command runs the official `uv` installer first and then installs the CLI.
- **WinGet** — Copilot CLI on Windows uses WinGet first and falls back to `npm` (Node.js 22+) when WinGet is unavailable.
- **Git for Windows** — Kimi Code on Windows requires Git for Windows before its first launch.

After installation finishes, sign in or complete initial setup yourself in a terminal. The page shows the command to run for that CLI, such as `claude` or `hermes setup`.

Installing a CLI does not add it to your dispatch rules automatically. To use it in automatic dispatch, enable it under [Connect your own subscriptions](#connect-your-own-subscriptions) and choose it in **Subagent settings**. Desk does not handle CLI updates or uninstallation.

## Connect your own subscriptions

The [example configuration](../docs/examples/dispatch.json) starts with external providers disabled, **Lead** set to **Same as lead**, and the other built-in roles unchecked with empty candidate lists.

1. Copy the example outside the repository. In `tools`, add the [key](#platform-support) of each installed CLI you want to manage. For example, a verified Muse subscription uses `"muse": {"enabled": true, "billing": "plan"}`.
   - Use `plan` only after verifying the subscription and disabling pay-as-you-go fallback. Choose `metered` for usage-based billing.
   - Leave any new CLI out of `tools` if you only want to run it manually with `autoswarm run --agent` without dispatch checks.
2. Add model IDs, families or aliases to `roles[].models` and set `"enabled": true` on the roles you want to use. You can also import the file first, then add candidates, check the roles and save in Desk.
   - If multiple tools share a subscription, set `tools.<key>.quota_group` to the same nonempty string for each. Handoffs and lead transfers skip the entire group. Readings and approvals remain separate. Antigravity keeps its own two pools and does not accept this field.
3. Run `autoswarm config --import-dispatch PATH` to import your copy. Use the same `AUTOSWARM_HOME` for the CLI, Skill and Desk. Merge any local changes before reimporting because imports update existing rules.
   - For a managed tool that is `metered` or has unknown quota, you can run a named call after explicit user approval by passing `--model` with `--allow-metered` or `--allow-unknown` on `autoswarm run --agent` or `autoswarm handoff --agent`. Neither flag can bypass a known stop line.

Run `npm start -- --quota` from this branch’s `desktop` directory to open the quota page. Set `AUTOSWARM_DESK_MANAGE_SKILLS=0` to skip automatic Skill installation and updates.

### Platform support

| Platform (`tools` key) | Pool(s) | Subscription quota reader | Model catalog & effort | Native quota-stop signal |
| --- | --- | --- | --- | --- |
| Codex (`codex`) | `codex` | Native `app-server` (5h, weekly) | Native `model/list`, family or full ID + effort | `usageLimitExceeded` |
| Antigravity (`agy`) | `gemini`, `3p` | Native `agy usage --json` (5h, weekly) | `agy models`, family + effort, or full ID (includes effort) | Structured quota error |
| Claude Code (`claude`) | `claude` | `statusLine` JSON / `AUTOSWARM_CLAUDE_QUOTA_FILE` | Native [model aliases](https://code.claude.com/docs/en/model-config) + effort | `rate_limit_event` + error |
| OpenCode (`opencode`) | `opencode` | `opencode-go/` via `AUTOSWARM_OPENCODE_GO_KEY`, or quota file | v1 `opencode models`, v2 ACP, variants per model | Structured quota error (v1 JSON / v2 ACP `provider.quota`) |
| Cursor (`cursor`) | `cursor` | ACP `quota/status` if advertised, or quota file | `--list-models`, full ID includes effort | ACP quota error |
| Copilot CLI (`copilot`) | `copilot` | Native `account.getQuota` (finite `premium_interactions`), or quota file | ACP / CLI options, `--reasoning-effort` when supported | ACP quota error |
| Muse (`muse`) | `muse` | Native MSP `usage/read` (last 10 min), or quota file | Newer MSP `model/list` or manual full ID, effort per model | Terminal MSP `modelError` with `quota` object |
| CodeBuddy (`codebuddy`) | `codebuddy` | ACP `quota/status` if advertised, or quota file | ACP catalog, effort per model | ACP quota error |
| Hermes (`hermes`) | `hermes` | Native `hermes usage --json` (default model only), or quota file | ACP catalog, effort if advertised | Structured `billing` / `usage_window` or ACP quota signal |
| Nanobot (`nanobot`) | `nanobot` | Quota file only (no native reader) | Native SDK / ACP catalog, effort per preset | No distinct signal in the current bridge |
| DeepSeek Harness (`dsh`) | `dsh` | ACP `quota/status` if advertised, or quota file | ACP `provider/model` routes, effort if advertised | ACP quota error |
| Grok Build (`grok`) | `grok` | ACP `quota/status` if advertised, or quota file | ACP catalog / `--model`, `--reasoning-effort` | Machine code `subscription:free-usage-exhausted` or ACP quota |
| Kimi Code (`kimi`) | `kimi` | Native local `web --no-open` KAP (managed models only), or quota file | ACP model aliases, `thinking` effort control | ACP quota error |
| JiuwenSwarm (`jiuwen`) | `jiuwen` | Quota file only (no native reader) | Native `model.list`, no effort option | `quota_exhausted` for the active request |

### Claude Code quota readings

For a Claude Code subscription, have your [statusLine script](https://code.claude.com/docs/en/statusline) save a JSON object with the top-level `rate_limits` field. Keep only `used_percentage` and `resets_at` under `five_hour` and `seven_day`. No conversation content is needed. AutoSwarm leaves Claude Code settings untouched.

The default file is `autoswarm-statusline.json` in the Claude Code configuration directory (`CLAUDE_CONFIG_DIR` or `~/.claude`). To reuse an existing file, set `AUTOSWARM_CLAUDE_QUOTA_FILE` to its absolute path for both Desk and the CLI. With this override, only the specified file is read. Automatic dispatch skips this account if the file is missing, older than ten minutes or contains no valid quota window.

### Platform quota readers

New tools query their default account. Native checks skip custom launch flags and nonempty `providers.<tool>.args` because the active account can differ. Use a verified quota file in that case.

- **OpenCode Go** requires `AUTOSWARM_OPENCODE_GO_KEY` for the same subscription as your CLI. The probe contacts the [official usage endpoint](https://opencode.ai/docs/console/go). Only `opencode-go/` model IDs are covered.
- **Copilot** requires [`account.getQuota` with refresh support](https://github.com/microsoft/copilot-sdk/blob/v2.0.17-preview.26/nodejs/src/generated/rpc.ts) and a finite `premium_interactions` allowance with a verified reset. Older `quotaSnapshots`-only replies, estimated monthly resets and custom providers are skipped.
- **Kimi Code** queries managed models through a temporary [KAP service](https://github.com/MoonshotAI/kimi-code/blob/fb9d7e33f5c6e99e42efe91226c3baefe047495a/packages/kap-server/src/routes/oauth.ts) using `kimi web --no-open` on `127.0.0.1`. The probe skips unverifiable readings such as [rolling windows reporting zero use](https://github.com/MoonshotAI/kimi-code/issues/3908).
- **Hermes** uses [`hermes usage --json`](https://github.com/NousResearch/hermes-agent/blob/main/hermes_cli/subcommands/usage.py) for the default account and verifies the active model before assigning work.
- **Muse** uses [MSP `usage/read`](https://github.com/meta-models/muse-code-sdk/blob/main/schema/msp/msp.d.ts) for observations up to ten minutes old.
- **Cursor, Grok Build, CodeBuddy and dsh** require the installed version to advertise the [ACP `quota/status` draft](https://github.com/agentclientprotocol/agent-client-protocol/blob/main/docs/protocol/v1/draft/quotas.mdx) and report a single unambiguous plan. Some versions lack this API.

### Explicit quota files

All 11 newly added CLIs support an explicit local quota file through `AUTOSWARM_<UPPERCASE_KEY>_QUOTA_FILE` (for example `AUTOSWARM_CURSOR_QUOTA_FILE`, `AUTOSWARM_OPENCODE_QUOTA_FILE` or `AUTOSWARM_DSH_QUOTA_FILE`). Claude Code continues to use `AUTOSWARM_CLAUDE_QUOTA_FILE` with its `statusLine` format above.

- **Precedence** Native readers run by default. Once `AUTOSWARM_<KEY>_QUOTA_FILE` is set (use the same absolute path in both Desk and the CLI), AutoSwarm reads **only** that file and never falls back to a native reader.
- **Source and validation** Use a trusted subscription export up to 64 KiB. The observation must be at most ten minutes old and each reset must be in the future. The tool key and the exact model ID must match the requested route.
- **Format** Supply Unix seconds or timestamps with a time zone for `observed_at` and `resets_at`. Include the actual `five_hour`, `weekly` or `monthly` windows reported by the subscription. Each `used_percentage` is the proportion already used, from 0 to 100.

The example uses expired timestamps, so copying it cannot authorize dispatch.

```json
{
  "tool": "cursor",
  "models": ["example-model-high"],
  "observed_at": "2025-01-01T00:00:00Z",
  "windows": {
    "five_hour": {
      "used_percentage": 25,
      "resets_at": "2025-01-01T05:00:00Z"
    },
    "weekly": {
      "used_percentage": 40,
      "resets_at": "2025-01-08T00:00:00Z"
    }
  }
}
```
