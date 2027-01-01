**Original project [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [Overview and usage](https://github.com/HKUDS/AutoSwarm/blob/main/README.md) · [Installation](https://github.com/HKUDS/AutoSwarm/blob/main/README.md#install)

# AutoSwarm · FunekoZ

[简体中文](README.zh-CN.md) · [Eight role guides](src/autoswarm/assets/references/roles.md)

This community fork adds role-based dispatch, quota checks and checkpoint handoffs to AutoSwarm. If a worker exhausts its subscription quota, another eligible worker can pick up the remaining steps.

## Give each role a clear assignment

The lead reads eight short selection rules, then loads the detailed instructions for the role it needs. For example, the deputy challenges a decision independently. The secretary tracks dependencies and handoffs between workers. Each role has its own instructions and candidate list.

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

Open **Settings → Auto dispatch** to change roles, candidates, quota limits and “Ask me first” rules. **Quota and usage** separates subscription balances from seven days of local token records. Open a subtask row to inspect the checkpoint and both sides of a handoff.

[New Desk controls and setup](desktop/README.md) · [Eight-role example](docs/examples/dispatch.json)

These features ship in the source on this repository’s `personal` branch. Use `https://github.com/FunekoZ/AutoSwarm.git` as the clone URL when following the upstream guide.

<!-- contributors:start -->
<!-- contributors:end -->
