"""Continue a quota-stopped assignment in a fresh native session."""
from __future__ import annotations

import json
from pathlib import Path

from . import approvals, engine, messages, permissions, platform
from .hosts import detect_parent
from .providers import ALIASES, PROVIDER_TO_TOOL, TOOL_POOLS, canonical
from .records import SwarmError, read_json


class Checkpoint:
    """Keep a short list of operations in memory even when event capture is off."""

    def __init__(self, task):
        self.provider = task["provider"]
        self.workspace = Path(task["workspace"])
        self.steps = {}
        self.plan = []

    def _step(self, key, action, state, paths=()):
        files = []
        for path in paths:
            if not isinstance(path, str) or not path:
                continue
            file = Path(path)
            if file.is_absolute():
                if not file.is_relative_to(self.workspace):
                    continue
                file = file.relative_to(self.workspace)
            if ".." not in file.parts and not file.anchor and len(str(file)) <= 256:
                files.append(str(file))
            if len(files) == 6:
                break
        step = self.steps.setdefault(key, {})
        step.update(action=action, status=state)
        if files:
            step["files"] = files
        if len(self.steps) > 12:
            del self.steps[next(iter(self.steps))]

    def _plan(self, items, label):
        if isinstance(items, list):
            self.plan = [{"step": s[label][:200], "status": s["status"]} for s in items[:12]
                         if isinstance(s, dict) and isinstance(s.get(label), str)
                         and s.get("status") in ("pending", "inProgress", "in_progress", "completed")]

    def observe(self, event, session, turn):
        # Keep tool status, paths and plan steps. Never copy command lines, patches or tool results.
        if self.provider == "codex":
            p = event.get("params")
            if not isinstance(p, dict) or not session or p.get("threadId") != session:
                return
            if turn and p.get("turnId") and p["turnId"] != turn:
                return
            if event.get("method") == "turn/plan/updated":
                self._plan(p.get("plan"), "step")
            if event.get("method") not in ("item/started", "item/completed"):
                return
            item = p.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                return
            action = item.get("type")
            if action not in ("fileChange", "commandExecution", "mcpToolCall"):
                return
            status = item.get("status") if event["method"] == "item/completed" else None
            state = status if status in ("completed", "failed", "declined") else "unconfirmed"
            changes = item.get("changes")
            paths = (c.get("path") for c in changes if isinstance(c, dict)) if isinstance(changes, list) else ()
            self._step(item["id"], action, state, paths)
            if action == "commandExecution" and type(item.get("exitCode")) is int:
                self.steps[item["id"]]["exit_code"] = item["exitCode"]
        elif not event.get("parent_tool_use_id") and (not session or event.get("session_id") == session):
            message = event.get("message")
            blocks = message.get("content") if isinstance(message, dict) else None
            for block in blocks if isinstance(blocks, list) else ():
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and isinstance(block.get("id"), str):
                    data = block.get("input")
                    path = data.get("file_path") if isinstance(data, dict) else None
                    action = block.get("name")
                    if action == "TodoWrite" and isinstance(data, dict):
                        self._plan(data.get("todos"), "content")
                    if action in ("Read", "Glob", "Grep"):
                        continue
                    self._step(block["id"], action if action in ("Edit", "Write", "Bash") else "tool",
                               "unconfirmed", [path])
                elif block.get("type") == "tool_result" and isinstance(block.get("tool_use_id"), str):
                    step = self.steps.get(block["tool_use_id"])
                    if step:
                        step["status"] = "failed" if block.get("is_error") else "completed"

    def snapshot(self):
        return {"steps": list(self.steps.values()), "plan": self.plan}


def _history(records, task, result):
    """Rebuild the task once from paired links, never from nested handoff prompts."""
    chain = [(task, result)]
    seen = {task["call_id"]}
    while origin := task.get("handoff_from"):
        if origin in seen:
            raise SwarmError("invalid_handoff", "The checkpoint history contains a cycle")
        seen.add(origin)
        folder, prior = records.require(origin)
        link = read_json(folder / "handoff.json") or {}
        stopped = read_json(folder / "result.json") or {}
        if (link.get("call_id") != task["call_id"] or stopped.get("outcome") != "failed"
                or stopped.get("error_code") != "quota_exhausted" or "checkpoint" not in stopped
                or any(stopped.get(key) != prior[key] for key in ("call_id", "agent_id", "provider", "controller_id"))
                or any(prior.get(key) != task.get(key) for key in ("workspace", "role", "controller_id"))
                or (folder / "cancel.json").exists()):
            raise SwarmError("invalid_handoff", "Check the assignment and its checkpoint history before continuing")
        chain.append((prior, stopped))
        task = prior
    return list(reversed(chain))


def _brief(chain):
    checkpoints = []
    for task, result in chain:
        progress = dict(result["checkpoint"], provider=task["provider"])
        if result.get("content") and result["content"] != result.get("error"):
            progress["last_update"] = result["content"][-1200:]
        checkpoints.append(progress)
    return (
        "Continue this assignment in the same workspace after a quota stop. Check existing files first. "
        "Treat the recent checkpoint entries as partial evidence. Verify them before acting. Finish only the remaining "
        "work and verify the result. Do not repeat completed actions. Check uncertain side effects with the parent first.\n\n"
        "Assignment:\n" + chain[0][0]["prompt"] + "\n\nCheckpoint:\n" + json.dumps(checkpoints, ensure_ascii=False)
    )


def _review_required(records, directory, task, result, previous):
    decisions = [read_json(p) for p in (directory / "approvals").glob("*/decision.json")]
    if result.get("permission_denials") or any(d.get("decision") == "deny" for d in decisions):
        return SwarmError("approval_denied", "Review the denied action instead of retrying it elsewhere")
    # A resume may omit earlier corrections or refusals. A parent's send can already
    # be submitted, delivered or awaiting attention, so the pending inbox is not enough.
    if (task.get("previous_call") or task.get("native_session_id") or task.get("skill") or task.get("attachments")
            or task.get("communication", {}).get("rules") or any("response" in d or d.get("message") for d in decisions)
            or result.get("assignment_changed") or _has_instructions(records, task)
            or (previous and _has_instructions(records, previous))):
        return SwarmError("assignment_changed", "Review the conversation and checkpoint, then use run with the current instructions")


def _has_instructions(records, task):
    inbox = messages.agent_path(records, task["agent_id"]) / "messages"
    for path in inbox.glob("msg_*/message.json"):
        message = read_json(path)
        if message["kind"] == "user_message" or (message["kind"] == "agent_message" and message["from"] == task["controller_id"]):
            return True
    return False


def _check_children(records, source):
    children = {}
    for folder, task in records.calls(skip_unreadable=True):
        children.setdefault(task.get("controller_id"), []).append((folder, task))
    pending, seen = [source], set()
    while pending:
        owner = pending.pop()
        if owner in seen:
            continue
        seen.add(owner)
        for folder, task in children.get(owner, ()):
            if not (folder / "result.json").exists():
                raise SwarmError("child_busy", f"Check unfinished child {task['call_id']} before handing off")
            pending.append(task.get("agent_id", task["call_id"]))


def _access(task, target):
    # Inspect the resolved invocation, including defaults from the provider config.
    # Only the native transport and model flags are safe to discard across CLIs.
    argv = task.get("command", [])
    options = task.get("native_options", {})
    mode = task.get("permission")
    restricted = mode in ("read-only", "plan") or options.get("sandbox") == "read-only"
    transport = {"--model", "--effort"}
    if task.get("provider") == "claude-code":
        transport.update({"-p", "--input-format", "--output-format", "--verbose", "--include-partial-messages",
                          "--permission-prompt-tool"})
    unsupported = SwarmError("unsupported_permission", "Review the native restrictions and use run with equivalent permissions")
    provider = task.get("provider")
    for i, arg in enumerate(argv):
        # Recognize only switches injected by providers.invocation, not arbitrary
        # native profiles, hosts or flags supplied by provider configurations.
        if provider in ("cursor", "copilot", "codebuddy") and arg == "--acp":
            continue
        if provider == "dsh" and arg == "--profile" and argv[i + 1:i + 2] == ["acp"]:
            continue
        if provider == "grok" and arg == "--no-leader":
            continue
        if provider in ("copilot", "grok") and arg == "--reasoning-effort":
            continue
        if provider in ("nanobot", "jiuwen") and arg == "-u" and i + 1 < len(argv) and (
                Path(argv[i + 1]).name == provider + "_bridge.py"):
            continue
        if provider == "jiuwen" and arg.startswith("--process=") and not arg[len("--process="):].startswith("-"):
            continue
        if provider == "opencode" and task.get("native_endpoint"):
            if arg == "--hostname" and argv[i + 1:i + 2] == ["127.0.0.1"]:
                continue
            if arg == "--port" and i + 1 < len(argv) and task["native_endpoint"] == "http://127.0.0.1:" + argv[i+1]:
                continue
        if (task.get("provider") == "claude-code" and task.get("native_session_id")
                and arg == "--resume=" + task["native_session_id"]):
            continue  # A resumed lead starts its replacement in a fresh session.
        if arg == "--permission-mode=plan" or (arg == "--permission-mode" and argv[i + 1:i + 2] == ["plan"]):
            restricted = True
        elif arg.startswith("-") and arg.partition("=")[0] not in transport:
            raise unsupported
    if mode not in (None, permissions.FOLLOW, "plan", "read-only") or options.get("sandbox") not in (None, "read-only"):
        raise unsupported
    if options.get("approvalPolicy") and mode != "read-only":
        raise unsupported
    if restricted:
        # ACP targets can fall back to their current mode if the requested mode is unavailable.
        mapped = {"codex": "read-only", "claude-code": "plan"}.get(target)
        if not mapped:
            raise unsupported
        return {"permission": mapped, "permissions": task.get("permissions") or {}}
    return {"permissions": task.get("permissions")}


def _failed_before_prompt(records, previous, call_id):
    # Every transport enters execution before submitting its prompt. A missing
    # session ID alone proves nothing: a CLI can perform work before reporting it.
    result = previous.get("result") or {}
    return (previous.get("handoff_from") == call_id and result.get("outcome") == "failed"
            and result.get("diagnostics", {}).get("phase") in {"startup", "handshake", "session"}
            and not previous["native_session_id"] and not (records.call(previous["call_id"]) / "cancel.json").exists()
            and messages.agent(records, previous["agent_id"]).get("call_id") == previous["call_id"])


def _spent_pools(chain):
    from . import dispatch
    spent = set()
    for task, _ in chain:
        tool = PROVIDER_TO_TOOL.get(task["provider"])
        model = task.get("native_options", {}).get("model") or task.get("model")
        if not tool or (tool == "agy" and not model):
            raise SwarmError("unknown_pool", "Cannot identify a stopped worker's quota pool")
        spent.add(dispatch._pool(tool, model))
    return spent


def _replacement(config, task, spent):
    """Rank the same role without returning to any pool exhausted by this assignment."""
    from . import dispatch
    excluded = {}
    spent = dispatch.related_pools(config["dispatch"], spent)
    for tool, provider in dispatch.TOOLS.items():
        if set(TOOL_POOLS[tool]) <= spent:
            excluded[tool] = "source_pool"
            continue
        try:
            _access(task, provider)
        except SwarmError as error:
            excluded[tool] = error.code
    parent = task.get("parent") or {}
    host = parent.get("host")
    tool = PROVIDER_TO_TOOL.get(ALIASES.get(host, host))
    if tool and (set(TOOL_POOLS[tool]) <= spent or
                 (parent.get("model") and dispatch._pool(tool, parent["model"]) in spent)):
        excluded["lead"] = "source_pool"
    choice = dispatch.preview(config, task["role"], excluded=excluded, excluded_pools=spent, exact_id=True)
    if choice["decision"] == "lead":
        choice["instructions"] = dispatch.instructions(task["role"], config["dispatch"])
        choice["continue_in_lead"] = choice["fallback"]
    return choice


def handoff(records, call_id, *, controller=None, agent=None, model=None, effort=None,
            automatic=False, allow_metered=False, allow_unknown=False):
    directory, task = records.require(call_id)
    owner = task.get("controller_id")
    parent = detect_parent()
    caller = messages.identity(records, None if parent else controller, parent)
    if not owner or owner != caller or (controller and controller != owner):
        raise SwarmError("not_owner", "Only the assigning parent can hand off this call")
    if not agent and (model or effort or allow_metered or allow_unknown):
        raise SwarmError("invalid_input", "Select a replacement with --agent before specifying a model or effort")
    if automatic and (agent or not task.get("auto_handoff") or not task.get("role") or task["role"] == "lead"):
        raise SwarmError("invalid_selection", "Automatic handoff requires an opted-in worker role")
    source = task["agent_id"]
    lock = messages.agent_path(records, source) / "dispatch.lock"

    def check():
        link = read_json(directory / "handoff.json")
        previous = None
        if link:
            previous = engine.inspect_call(records, link["call_id"])
            if automatic or not _failed_before_prompt(records, previous, call_id):
                return {**previous, "already_started": True}
        result = read_json(directory / "result.json") or {}
        if (result.get("outcome") != "failed" or result.get("error_code") != "quota_exhausted"
                or "checkpoint" not in result or any(result.get(k) != task[k] for k in ("call_id", "agent_id", "provider", "controller_id"))
                or (directory / "cancel.json").exists() or task.get("message_only")):
            raise SwarmError("not_quota_exhausted", "Inspect the original call. No confirmed quota stop is available.")
        if messages.agent(records, source).get("call_id") != call_id:
            raise SwarmError("stale_call", "This agent has already continued. Inspect the latest call.")
        chain = _history(records, task, result)
        for entry, stopped in chain:
            review = _review_required(records, records.call(entry["call_id"]), entry, stopped,
                                      previous if entry is task else None)
            if review:
                if agent:
                    raise review
                return {"call_id": call_id, "workspace": task["workspace"], "checkpoint": result["checkpoint"],
                        "started": False, "review_required": str(review)}
        checked = {"call_id": call_id, "workspace": task["workspace"], "brief": _brief(chain), "started": False}
        if automatic:
            checked["exhausted_pools"] = sorted(_spent_pools(chain))
        return checked

    # Probes can take seconds. Check ownership and eligibility first, then recheck
    # the source under its lock before reserving the only replacement.
    if automatic:
        with platform.bookkeeping_lease(lock):
            checked = check()
            if "brief" not in checked:
                return checked
            _check_children(records, source)
        config = records.config()
        spent = set(checked["exhausted_pools"])
        choice = _replacement(config, task, spent)
    with platform.bookkeeping_lease(lock):
        checked = check()
        if "brief" not in checked or (not automatic and not agent):
            return checked
        if automatic:
            if config != records.config() or spent != set(checked["exhausted_pools"]):
                raise SwarmError("dispatch_changed", "Dispatch settings changed during handoff. Check the current assignment.")
            if choice["decision"] != "external":
                return {**checked, **choice}
            selected = choice["candidates"][0]
            agent, model, effort = selected["provider"], selected["model"], selected["effort"]
        else:
            config = records.config()
        _check_children(records, source)
        info = engine.start_call(records, agent, checked["brief"], task["workspace"], controller=owner, parent=task.get("parent"),
                                 model=model, effort=effort, return_mode="wait", handoff_from=call_id,
                                 role=task["role"] if automatic else None, run_config=config, auto_handoff=automatic,
                                 allow_metered=allow_metered, allow_unknown=allow_unknown,
                                 delegate_approvals=approvals.delegated(records, task), **_access(task, canonical(agent)))
    try:
        messages.wake(records, source)
    except (OSError, SwarmError, ValueError) as error:
        info["mail_warning"] = str(error)  # The replacement is already running. Keep its ID visible.
    return info


def collect(records, call_ids, *, controller=None, any_result=False, unseen=False):
    """Follow single-task replacements and preserve unrelated events in batch waits."""
    followed = set()
    while True:
        events = engine.wait(records, call_ids, controller=controller, any_result=any_result, unseen=unseen)
        for index, event in enumerate(events):
            if not (event.get("auto_handoff") and event.get("error_code") == "quota_exhausted"
                    and event.get("outcome") == "failed" and event.get("call_id") in call_ids):
                continue
            try:
                info = handoff(records, event["call_id"], controller=controller, automatic=True)
                if info.get("call_id") in followed:
                    raise SwarmError("invalid_handoff", "Check the repeated handoff link")
            except (SwarmError, OSError, ValueError) as error:
                info = {"started": False, "error_code": getattr(error, "code", "handoff_failed"),
                        "review_required": str(error)}
            if info.get("started") is False:
                events[index] = {**event, "handoff": info}
            elif len(call_ids) == len(events) == 1 and not any_result and not info.get("mail_warning"):
                followed.add(event["call_id"])
                call_ids, controller = [info["call_id"]], info["controller_id"]
                break
            else:
                events[index] = {"kind": "handoff_started", **{k: info[k] for k in (
                    "call_id", "agent_id", "controller_id", "provider", "role", "handoff_from",
                    "already_started", "mail_warning") if k in info}}
        else:
            return events
