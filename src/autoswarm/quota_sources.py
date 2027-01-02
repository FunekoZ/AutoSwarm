"""Additional subscription readers. Never infer entitlement from token history."""
from __future__ import annotations

import http.client
import json
import os
import time
from pathlib import Path

from . import __version__, dispatch_inputs as inputs, models, providers, subscriptions

SOURCES = {**subscriptions.SOURCES, "opencode": "opencode_go", "muse": "muse_msp", "hermes": "hermes_usage"}
MAX_AGE = inputs.SAMPLE_AGE


def _sample(slots, observed):
    now = time.time()
    stamp = inputs._reset(observed)
    if not stamp or stamp > now or not slots:
        raise ValueError("Missing or invalid subscription observation")
    return {**inputs._pool(slots, now, stale=now - stamp > MAX_AGE), "observed_at": stamp}


def _used(percent, reset):
    reset = inputs._reset(reset)
    if not inputs._valid_number(percent, 100) or not reset:
        raise ValueError("Invalid usage window")
    return inputs._window(100 - percent, reset)


def _file(tool, path):
    # Only an explicit local export, never a project-relative file. Bind to the
    # actual launch IDs so an API-key route cannot borrow another model's plan.
    path = Path(path).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Invalid subscription path")
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("Oversized subscription sample")
    value = json.loads(data)
    ids = value["models"]
    if (value["tool"] != tool or not isinstance(ids, list) or not ids
            or not all(isinstance(key, str) and key.strip() and key.isprintable() for key in ids)):
        raise ValueError("Missing subscription scope")
    windows = value["windows"]
    if not isinstance(windows, dict) or windows.keys() - {"five_hour", "weekly", "monthly"}:
        raise ValueError("Unknown subscription period")
    slots = {name: _used(row["used_percentage"], row["resets_at"]) for name, row in windows.items()}
    return {**_sample(slots, value["observed_at"]), "models": ids}


def _muse(command):
    # Muse MSP schema v1, usage/read gives the last observation in milliseconds.
    data = models.muse_query(command, "usage/read", timeout=15)["usage"]
    slots = {}
    for key, name in (("weekly", "weekly"), ("window", "five_hour")):
        row = data[key]
        if key == "window" and row["windowDurationMins"] != 300:
            raise ValueError("Unexpected subscription period")
        used = row["usedPercent"]
        if type(used) is not int or used < 0:
            raise ValueError("Invalid Muse usage")
        slots[name] = _used(min(100, used), row["resetsAtMs"] / 1000)
    return _sample(slots, data["observedAtMs"] / 1000)


def _go():
    # An opt-in Go key for this exact account. No reading auth stores, no
    # redirect to other origins, no usage queries for arbitrary API providers.
    key = os.environ.get("AUTOSWARM_OPENCODE_GO_KEY")
    if not key:
        raise ValueError("OpenCode Go key unavailable")
    client = http.client.HTTPSConnection("opencode.ai", timeout=10)
    try:
        client.request("GET", "/inference/go/v1/usage", headers={"Authorization": "Bearer " + key})
        reply = client.getresponse()
        if reply.status != 200:
            raise ValueError("Go subscription unavailable")
        usage = json.loads(reply.read(65536))["usage"]
    finally:
        client.close()
    slots = {}
    for key, period in (("rolling", "five_hour"), ("weekly", "weekly"), ("monthly", "monthly")):
        value = usage[key]
        if value["status"] not in {"ok", "rate-limited"}:
            raise ValueError("Invalid Go subscription state")
        slots[period] = _used(100 if value["status"] == "rate-limited" else value["percent"], value["resetsAt"])
    return {**_sample(slots, time.time()), "prefix": "opencode-go/"}


def _hermes(command):
    data = json.loads(inputs._capture(command, "usage", "--json"))
    if data.get("unavailable_reason") or not data.get("provider"):
        raise ValueError("No Hermes subscription")
    slots = {}
    labels = {"session": "five_hour", "current session": "five_hour", "5h": "five_hour",
              "weekly": "weekly", "current week": "weekly", "7d": "weekly"}
    for row in data["windows"]:
        label = row["label"].casefold()
        period = labels.get(label)
        # A narrower family cap can never increase the available allowance.
        if period is None and label in ("opus week", "sonnet week"):
            period = "weekly"
        if period is None:
            raise ValueError("Unrecognized Hermes subscription window")
        window = _used(row["used_percent"], row["resets_at"])
        if period not in slots or slots[period]["left"] > window["left"]:
            slots[period] = window
    return {**_sample(slots, data["fetched_at"]), "default_only": True}


def _acp(config, tool):
    # ACP v1 draft. Initialization only: never open a session or send a prompt.
    # Pool IDs are opaque. Do not guess between multiple entitlements or
    # interpret a currency balance, context occupancy or token count as a plan.
    command = providers.invocation({"provider": tool}, config)
    with inputs._ProbeLines(command, timeout=15) as lines:
        reply = models._rpc(lines, 1, "initialize", {
            "protocolVersion": 1, "clientInfo": {"name": "autoswarm", "version": __version__},
            "clientCapabilities": {},
        }, reply_to_requests=True)
        if not isinstance(reply.get("agentCapabilities", {}).get("quota"), dict):
            return None
        pools = models._rpc(lines, 2, "quota/status", {}, reply_to_requests=True)["pools"]
    if not isinstance(pools, list) or len(pools) != 1 or pools[0].get("state") not in (None, "available", "exhausted"):
        raise ValueError("Ambiguous account quota")
    periods = {"PT5H": "five_hour", "P7D": "weekly", "P1W": "weekly", "P1M": "monthly"}
    slots = {}
    for meter in pools[0]["meters"]:
        period = periods[meter["window"]]
        if period in slots or not meter.get("meterId") or meter.get("unit"):
            raise ValueError("Ambiguous account window or spend meter")
        used = 100 if meter.get("status") == "exceeded" else meter["usedPercent"]
        slots[period] = _used(used, meter["resetsAt"])
    if pools[0].get("state") == "exhausted" and not any(slot["left"] == 0 for slot in slots.values()):
        raise ValueError("Unknown exhausted window")
    return _sample(slots, time.time())


def lookup(config, tool, command):
    path = os.environ.get(f"AUTOSWARM_{tool.upper()}_QUOTA_FILE")
    source = "subscription_file" if path is not None else SOURCES.get(tool, "unsupported")
    snapshot = {"source": source, "models": [], "pools": {}, "error": ""}
    try:
        if path is not None:
            pool = _file(tool, path)
        elif config.get("providers", {}).get(tool, {}).get("args") or any(
                arg.startswith("-") for arg in command[1:]):
            # A profile or routing override may refer to another account.
            raise ValueError("Native launch overrides")
        elif tool in subscriptions.SOURCES:
            snapshot["pools"], errors = subscriptions.read(tool, command)
            snapshot["error"] = "; ".join(errors)
            return snapshot
        elif tool == "opencode":
            pool = _go()
        elif tool == "muse":
            pool = _muse(command)
        elif tool == "hermes":
            pool = _hermes(command)
        elif tool in {"cursor", "grok", "codebuddy", "dsh"}:
            pool = _acp(config, tool)
            if pool is None:
                snapshot["error"] = "CLI does not advertise ACP quota/status"
                return snapshot
            snapshot["source"] = "acp_quota"
        else:
            snapshot["error"] = "No native subscription reader"
            return snapshot
        snapshot["pools"] = {tool: pool}
    except (*inputs.PROBE_ERRORS, KeyError, TypeError, ValueError, AttributeError, OverflowError,
            RuntimeError, http.client.HTTPException):
        snapshot["error"] = "Subscription reading unavailable"
    return snapshot
