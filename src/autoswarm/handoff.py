"""Continue a quota-stopped assignment in a fresh native session."""
from __future__ import annotations

import json
from pathlib import Path

from . import approvals, engine, messages, permissions, platform
from .hosts import detect_parent
from .providers import canonical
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


def _brief(task, result):
    progress = dict(result["checkpoint"])
    if result.get("content") and result["content"] != result.get("error"):
        progress["last_update"] = result["content"][-1200:]
    return (
        "Continue this assignment in the same workspace after a quota stop. Check existing files first. "
        "Treat the recent checkpoint entries as partial evidence. Verify them before acting. Finish only the remaining "
        "work and verify the result. Do not repeat completed actions. Check uncertain side effects with the parent first.\n\n"
        "Assignment:\n" + task["prompt"] + "\n\nCheckpoint:\n" + json.dumps(progress, ensure_ascii=False)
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
    transport = {"-p", "--input-format", "--output-format", "--verbose", "--include-partial-messages",
                 "--permission-prompt-tool", "--model", "--effort"}
    unsupported = SwarmError("unsupported_permission", "Review the native restrictions and use run with equivalent permissions")
    for i, arg in enumerate(argv):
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


def _replacement(config, task):
    """Rank the original role again. Both supported sources have one pool each."""
    from . import dispatch
    excluded = {}
    for tool, provider in dispatch.TOOLS.items():
        if provider == task["provider"]:
            excluded[tool] = "source_pool"
            continue
        try:
            _access(task, provider)
        except SwarmError as error:
            excluded[tool] = error.code
    host = (task.get("parent") or {}).get("host")
    if host == task["provider"] or (host == "claude" and task["provider"] == "claude-code"):
        excluded["lead"] = "source_pool"
    # Always use the saved ID. A renamed role must not turn into an unrelated
    # role whose display name happens to match the old ID.
    choice = dispatch.preview(config, task["role"], excluded=excluded)
    if choice["id"] != task["role"]:
        raise SwarmError("unknown_role", "The original role is no longer configured")
    if choice["decision"] == "lead":
        choice["instructions"] = dispatch.instructions(task["role"], config["dispatch"])
        if excluded.get("lead") == "source_pool":
            choice["review_required"] = "The host shares the exhausted pool. Review the checkpoint before continuing."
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
    if automatic and (agent or not task.get("auto_handoff") or task.get("handoff_from") or not task.get("role")):
        raise SwarmError("invalid_selection", "Automatic handoff requires an initial role assignment")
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
        review = _review_required(records, directory, task, result, previous)
        if review:
            if agent:
                raise review
            return {"call_id": call_id, "workspace": task["workspace"], "checkpoint": result["checkpoint"],
                    "started": False, "review_required": str(review)}
        brief = _brief(task, result)
        return {"call_id": call_id, "workspace": task["workspace"], "brief": brief, "started": False}

    # Probes can take seconds. Check ownership and eligibility first, then recheck
    # the source under its lock before reserving the only replacement.
    if automatic:
        with platform.bookkeeping_lease(lock):
            checked = check()
            if "brief" not in checked:
                return checked
            _check_children(records, source)
        config = records.config()
        choice = _replacement(config, task)
    with platform.bookkeeping_lease(lock):
        checked = check()
        if "brief" not in checked or (not automatic and not agent):
            return checked
        if automatic:
            if config != records.config():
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
                                 role=task["role"] if automatic else None, run_config=config,
                                 allow_metered=allow_metered, allow_unknown=allow_unknown,
                                 delegate_approvals=approvals.delegated(records, task), **_access(task, canonical(agent)))
    try:
        messages.wake(records, source)
    except (OSError, SwarmError, ValueError) as error:
        info["mail_warning"] = str(error)  # The replacement is already running. Keep its ID visible.
    return info


def collect(records, call_ids, *, controller=None, any_result=False, unseen=False):
    """Follow one replacement for a single wait, or report its ID alongside other events."""
    events = engine.wait(records, call_ids, controller=controller, any_result=any_result, unseen=unseen)
    for index, event in enumerate(events):
        if not (event.get("auto_handoff") and event.get("error_code") == "quota_exhausted"
                and event.get("outcome") == "failed" and event.get("call_id") in call_ids):
            continue
        try:
            info = handoff(records, event["call_id"], controller=controller, automatic=True)
        except (SwarmError, OSError, ValueError) as error:
            info = {"started": False, "error_code": getattr(error, "code", "handoff_failed"),
                    "review_required": str(error)}
        if info.get("started") is False:
            events[index] = {**event, "handoff": info}
        elif len(call_ids) == len(events) == 1 and not any_result and not info.get("mail_warning"):
            # Never chain automatic attempts if the replacement also stops.
            return engine.wait(records, [info["call_id"]], controller=info["controller_id"], unseen=unseen)
        else:
            events[index] = {"kind": "handoff_started", **{k: info[k] for k in (
                "call_id", "agent_id", "controller_id", "provider", "role", "handoff_from",
                "already_started", "mail_warning") if k in info}}
    return events
