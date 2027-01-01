"""Let a lead delegate the remaining work without moving its native session."""
from __future__ import annotations

import os
import time
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import quote

from . import approvals, dispatch, dispatch_inputs, engine, handoff, messages, platform, providers
from .hosts import detect_parent
from .records import SwarmError, read_json


POOL_TO_TOOL = {"codex": "codex", "claude": "claude", "gemini": "agy", "3p": "agy"}


def _active_lead(records, owner, call_id):
    directory, task = records.require(call_id)
    if task.get("role") != "lead":
        raise SwarmError("not_lead", "Only the current lead can transfer its work")
    if (messages.agent(records, owner).get("call_id") != call_id or (directory / "cancel.json").exists()
            or (directory / "result.json").exists() or not platform.running(read_json(directory / "handle.json"))):
        raise SwarmError("stale_call", "The originating lead is no longer active")
    return task


def _caller(records, controller):
    parent = detect_parent()
    current = os.environ.get("AUTOSWARM_CALL_ID")
    # Native sandboxes may remove AUTOSWARM_CALL_ID. Match the running session
    # before considering an explicit controller, just as for normal delegation.
    owner = messages.running_agent(records, parent) if parent and not current else None
    if current:
        owner = messages.identity(records)
    if controller and not owner:
        owner = messages.identity(records, None if parent else controller, parent)
    if controller and controller != owner:
        raise SwarmError("not_owner", "The controller does not match this session")
    if owner and owner.startswith("call_"):
        if not current and not parent:
            raise SwarmError("not_owner", "A controller ID alone cannot identify a running lead")
        task = _active_lead(records, owner, current or messages.agent(records, owner)["call_id"])
        return owner, parent, task
    if owner and not parent:
        parent = messages.agent(records, owner).get("parent")
    return owner, parent, None


def _pool(parent, task, requested):
    if task:
        host = task["provider"]
        model = task.get("native_options", {}).get("model") or task.get("model")
    else:
        host = (parent or {}).get("host")
        model = (parent or {}).get("model")
    host = providers.ALIASES.get(host, host)
    known = {"claude-code": "claude", "codex": "codex"}.get(host)
    if host == "antigravity":
        if model:
            known = dispatch._pool("agy", model)
        elif requested and POOL_TO_TOOL.get(requested) != "agy":
            raise SwarmError("source_mismatch", "Antigravity uses the gemini or 3p pool")
    elif task and not known:
        raise SwarmError("unknown_source", "The managed lead has no supported subscription pool")
    if known and requested and known != requested:
        raise SwarmError("source_mismatch", "The specified pool does not match the current lead")
    if not known and requested not in POOL_TO_TOOL:
        raise SwarmError("unknown_source", "Identify this lead's subscription with --from-pool")
    return known or requested


def _previous(records, owner, workspace, pool):
    # The launch record doubles as the reservation. A controller can start
    # another transfer after collecting the prior result with wait/receive.
    for directory, task in records.calls(skip_unreadable=True):
        trail = task.get("lead_transfer_from")
        if not trail or (directory / "received.json").exists():
            continue
        if owner:
            if task.get("controller_id") != owner:
                continue
        elif (task.get("parent") or not task["controller_id"].startswith("main_")
              or trail != [pool] or Path(task["workspace"]) != workspace):
            continue
        if (directory / "handle.json").exists() or (directory / "result.json").exists():
            return task
    return None


def transfer(records, *, controller=None, from_pool=None, brief=None, cwd=None, confirmed=None):
    """Probe on every request. Only a brief requests a new background lead."""
    if brief is not None and not brief.strip():
        raise SwarmError("invalid_input", "Provide a non-empty lead transfer brief")
    config = records.config()
    settings = dispatch._validate(config.get("dispatch"))
    role = dispatch._find_role(settings, "lead", exact_id=True)
    mode = role.get("transfer_mode", "ask")
    result = dict(started=False, transfer_mode=mode, confirmation_required=False)
    if mode == "off":
        return dict(result, reason="off")

    owner, parent, task = _caller(records, controller)
    pool = _pool(parent, task, from_pool)
    tool = POOL_TO_TOOL[pool]
    limits = settings.get("limits", {}).get(pool, {})
    source = dict(pool=pool, five_hour=None, weekly=None,
                  stop_5h=limits.get("stop_5h", 1), stop_weekly=limits.get("stop_weekly", 1))
    result["source"] = source
    option = settings["tools"].get(tool, {})
    if not option.get("enabled") or option["billing"] != "plan":
        source["reason"] = "disabled" if not option.get("enabled") else "metered"
        return dict(result, reason=source["reason"])

    workspace = Path(cwd or (task or {}).get("workspace") or os.getcwd()).expanduser().resolve()
    excluded = {"lead": "source_pool"}
    trail = (pool,)
    if task:
        if workspace != Path(task["workspace"]):
            raise SwarmError("workspace_mismatch", "A managed lead must keep its workspace")
        # Resumes and messages share the first call's stable agent ID.
        original = records.require(owner)[1] if task.get("previous_call") else task
        trail = (*original.get("lead_transfer_from", ()), pool)
        for key, provider in dispatch.TOOLS.items():
            try:
                handoff._access(task, provider)
            except SwarmError as error:
                excluded[key] = error.code

    tools = {tool, *(item["tool"] for item in role["models"])}
    ready = [key for key, value in settings["tools"].items()
             if key in tools and key in dispatch.TOOLS and (key == tool or key not in excluded)
             and value["enabled"] and value["billing"] == "plan"]
    inputs = dispatch_inputs.read(config, ready)
    launch = brief is not None and (mode == "auto" or confirmed is not None)
    with platform.bookkeeping_lease(records.home / "lead-transfer.lock") if launch else nullcontext():
        if launch:
            if parent and not owner:
                owner = messages.identity(records, parent=parent)
                if owner.startswith("call_"):
                    raise SwarmError("stale_call", "The running lead changed during the probe")
            previous = _previous(records, owner, workspace, pool)
            if previous:
                return dict(result, reason="already_started", already_started=True,
                            call_id=previous["call_id"], controller_id=previous["controller_id"])
            if task:
                _active_lead(records, owner, task["call_id"])
        if records.config() != config:
            raise SwarmError("dispatch_changed", "Settings changed during the probe. Check the transfer again.")
        now = time.time()
        # A reset can pass while a slower provider's probe is still running.
        for snapshot in inputs.values():
            for reading in snapshot.get("pools", {}).values():
                if any(window and window.get("reset") is not None and window["reset"] <= now
                       for window in (reading.get("five_hour"), reading.get("weekly"))):
                    reading["stale"] = True
        snapshot = inputs.get(tool, {})
        reading = snapshot.get("pools", {}).get(pool, {})
        reason = "stale" if reading.get("stale") else dispatch._quota(settings, pool, snapshot, now)[0]
        source.update(five_hour=reading.get("five_hour"), weekly=reading.get("weekly"), reason=reason)
        if reason and reason != "below_limit":
            return dict(result, reason=reason)
        choice = dispatch._choose(settings, role, inputs, now, excluded, excluded_pools=trail)
        result.update(choice)
        if choice["decision"] != "external":
            return dict(result, reason="no_candidate")
        selected = choice["candidates"][0]
        # Consent is for the advertised selection. Escape slashes in native
        # model IDs so they cannot be mistaken for a separate effort.
        result["confirmation_choice"] = "/".join(quote(selected[key], safe="")
                                                 for key in ("provider", "model", "effort") if selected[key])
        if confirmed is not None and confirmed != result["confirmation_choice"]:
            return dict(result, reason="choice_changed", confirmation_required=True)
        if mode == "ask" and confirmed is None:
            return dict(result, reason="confirmation_required", confirmation_required=True)
        if brief is None:
            return dict(result, reason="preview")
        access = handoff._access(task, selected["provider"]) if task else {}
        info = engine.start_call(
            records, selected["provider"], brief, workspace, parent=parent, controller=owner,
            model=selected["model"], effort=selected["effort"], role="lead", return_mode="wait",
            delegate_approvals=approvals.delegated(records, task or {}), run_config=config,
            lead_transfer_from=trail, **access)
        return {**result, **info, "started": True}
