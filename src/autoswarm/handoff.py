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


def _brief(records, task, result):
    # A resumed call's prompt may be just "continue". Recover the assignment as well.
    first, seen = task, set()
    while first.get("previous_call") and first["call_id"] not in seen:
        seen.add(first["call_id"])
        _, previous = records.require(first["previous_call"])
        if previous.get("agent_id") != task["agent_id"]:
            break
        first = previous
    request = task["prompt"]
    if first is not task:
        request = ("Original context (prior work may already be complete):\n" + first["prompt"]
                   + "\nCurrent request:\n" + request)
    progress = dict(result["checkpoint"])
    if result.get("content") and result["content"] != result.get("error"):
        progress["last_update"] = result["content"][-1200:]
    return (
        "Continue this assignment in the same workspace after a quota stop. Check existing files first. "
        "Treat the recent checkpoint entries as partial evidence. Verify them before acting. Finish only the remaining "
        "work and verify the result. Do not repeat completed actions. Check uncertain side effects with the parent first.\n\n"
        "Assignment:\n" + request + "\n\nCheckpoint:\n" + json.dumps(progress, ensure_ascii=False)
    )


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
    # A read-only review must not become a write-enabled task on another CLI.
    argv = task.get("command", [])
    plan = any(arg == "--permission-mode=plan" or (arg == "--permission-mode" and argv[i + 1:i + 2] == ["plan"])
               for i, arg in enumerate(argv))
    if plan or task.get("permission") in ("plan", "read-only") or task.get("native_options", {}).get("sandbox") == "read-only":
        for mode in ("read-only", "plan"):
            if mode in permissions.MODES.get(target, ()):
                return {"permission": mode, "permissions": task.get("permissions") or {}}
        raise SwarmError("unsupported_permission", "Choose a replacement with a read-only mode")
    return {"permissions": task.get("permissions")}


def handoff(records, call_id, *, controller=None, agent=None, model=None, effort=None):
    directory, task = records.require(call_id)
    owner = task.get("controller_id")
    parent = detect_parent()
    caller = messages.identity(records, None if parent else controller, parent)
    if not owner or owner != caller or (controller and controller != owner):
        raise SwarmError("not_owner", "Only the assigning parent can hand off this call")
    if not agent and (model or effort):
        raise SwarmError("invalid_input", "Select a replacement with --agent before specifying a model or effort")
    source = task["agent_id"]
    with platform.bookkeeping_lease(messages.agent_path(records, source) / "dispatch.lock"):
        link = read_json(directory / "handoff.json")
        if link:
            return {**engine.inspect_call(records, link["call_id"]), "already_started": True}
        result = read_json(directory / "result.json") or {}
        if (result.get("outcome") != "failed" or result.get("error_code") != "quota_exhausted"
                or "checkpoint" not in result or any(result.get(k) != task[k] for k in ("call_id", "agent_id", "provider", "controller_id"))
                or (directory / "cancel.json").exists() or task.get("message_only")):
            raise SwarmError("not_quota_exhausted", "Inspect the original call. No confirmed quota stop is available.")
        if messages.agent(records, source).get("call_id") != call_id:
            raise SwarmError("stale_call", "This agent has already continued. Inspect the latest call.")
        brief = _brief(records, task, result)
        if not agent:
            return {"call_id": call_id, "workspace": task["workspace"], "brief": brief, "started": False}
        if result.get("permission_denials") or any(read_json(p, {}).get("decision") == "deny"
                                                   for p in (directory / "approvals").glob("*/decision.json")):
            raise SwarmError("approval_denied", "Review the denied action instead of retrying it elsewhere")
        if result.get("assignment_changed") or any(m.get("kind") == "user_message" for m in messages.pending(records, source)):
            raise SwarmError("assignment_changed", "Review the updated instructions and use run with the revised assignment")
        _check_children(records, source)
        info = engine.start_call(records, agent, brief, task["workspace"], controller=owner, parent=task.get("parent"),
                                 model=model, effort=effort, return_mode="wait", handoff_from=call_id,
                                 delegate_approvals=approvals.delegated(records, task), **_access(task, canonical(agent)))
    try:
        messages.wake(records, source)
    except (OSError, SwarmError, ValueError) as error:
        info["mail_warning"] = str(error)  # The replacement is already running. Keep its ID visible.
    return info
