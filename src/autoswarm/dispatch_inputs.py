"""Read model IDs and subscription windows for initial role dispatch."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import models, platform, providers
from .records import SwarmError

CODEX_TIMEOUT = 15
AGY_TIMEOUT = 20
SAMPLE_AGE = 600
MODEL_ID = re.compile(r"[a-z0-9][a-z0-9._:/@-]*(?:\[1m\])?", re.IGNORECASE | re.ASCII)
CADENCE = re.compile(r"(?:^|-)(session|5h|5-hour|five[ -]hour|weekly)(?: limit)?$")
PROBE_ERRORS = (OSError, SwarmError, subprocess.TimeoutExpired)


def _valid_number(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum


def _reset(value):
    if isinstance(value, str):
        value = re.sub(r"\.(\d+)", lambda match: "." + match[1][:6].ljust(6, "0"), value, count=1)
        try:
            stamp = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value)
            value = stamp.timestamp() if stamp.tzinfo else None
        except (ValueError, OverflowError, OSError):
            return None
    return value if _valid_number(value, 253402300799) and value > 0 else None


def _window(left, reset):
    # Remove conversion noise without rounding percentages to whole numbers.
    return {"left": float(f"{left:.12g}"), "reset": _reset(reset)}


def _pool(slots, now, stale=False):
    stale = stale or any(window["reset"] is not None and window["reset"] <= now for window in slots.values())
    return {"five_hour": None, "weekly": None, **slots, "stale": stale}


def _model_ids(values):
    return list(dict.fromkeys(value for value in values if isinstance(value, str) and MODEL_ID.fullmatch(value)))


def _stop_probe(process):
    try:
        platform.stop_child(process, force=True)
    except OSError:
        if process.poll() is None:
            process.kill()


class _ProbeLines(models._Lines):
    def close(self):
        _stop_probe(self.process)
        super().close()


def _capture(command, *args):
    environment = {key: value for key, value in os.environ.items() if key not in models.IDENTITY}
    with subprocess.Popen([*command, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=environment, **platform.detached_options()) as process:
        try:
            stdout, _ = process.communicate(timeout=AGY_TIMEOUT)
        except subprocess.TimeoutExpired:
            _stop_probe(process)
            raise
        if process.returncode:
            raise SwarmError("dispatch_probe_failed", "Provider CLI did not return data")
    return stdout.decode("utf-8-sig", "replace")


def _codex_pool(reply):
    if not isinstance(reply, dict):
        return {}
    by_id = reply.get("rateLimitsByLimitId")
    source = reply.get("rateLimits") or (by_id.get("codex") if isinstance(by_id, dict) else None)
    if not isinstance(source, dict):
        return {}
    slots = {}
    for key in ("primary", "secondary"):
        value = source.get(key)
        if not isinstance(value, dict):
            continue
        duration, used = value.get("windowDurationMins"), value.get("usedPercent")
        if duration in (300, 10080) and _valid_number(used, 100):
            name = "five_hour" if duration == 300 else "weekly"
            slots[name] = _window(100 - used, value.get("resetsAt"))
    return {"codex": _pool(slots, time.time())} if slots else {}


def _choice(model, label, efforts):
    choice = {"id": model, "efforts": _model_ids(efforts)}
    if isinstance(label, str) and label.isprintable() and label:
        choice["label"] = label
    return choice


def _codex_models(lines):
    listed, seen = {}, set()
    params = {"includeHidden": False}
    for request_id in range(3, 13):
        page = models._rpc(lines, request_id, "model/list", params)
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            break
        for item in page["data"]:
            if not isinstance(item, dict) or item.get("hidden"):
                continue
            model = item.get("model") or item.get("id")
            if not isinstance(model, str) or not MODEL_ID.fullmatch(model) or model in listed:
                continue
            levels = item.get("supportedReasoningEfforts")
            efforts = [e.get("reasoningEffort") for e in levels if isinstance(e, dict)] if isinstance(levels, list) else []
            listed[model] = _choice(model, item.get("displayName"), efforts)
        cursor = page.get("nextCursor")
        if cursor is None:
            return list(listed.values())
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            break
        seen.add(cursor)
        params["cursor"] = cursor
    raise SwarmError("dispatch_probe_failed", "Codex model listing did not finish")


@contextmanager
def _codex_server(command):
    with _ProbeLines([*command, "app-server"], timeout=CODEX_TIMEOUT) as lines:
        models._rpc(lines, 1, "initialize", {"clientInfo": {"name": "autoswarm-dispatch", "version": "1"}})
        lines.send({"method": "initialized"})
        yield lines


def _codex(command):
    ids, pools, errors = [], {}, []
    with _codex_server(command) as lines:
        try:
            pools = _codex_pool(models._rpc(lines, 2, "account/rateLimits/read", None))
        except PROBE_ERRORS:
            pass
        if not pools:
            errors.append("Codex subscription quota unavailable")
        try:
            ids = [item["id"] for item in _codex_models(lines)]
        except PROBE_ERRORS:
            pass
        if not ids:
            errors.append("Codex model listing unavailable")
    return ids, pools, errors


def _agy_slot(bucket):
    id = bucket.get("bucket_id") or bucket.get("id")
    if not isinstance(id, str) or not id:
        return None
    id = id.lower().replace("_", "-")
    explicit = bucket.get("window")
    labels = (explicit,) if explicit else (id, bucket.get("display_name") or bucket.get("name"))
    for label in labels:
        cadence = CADENCE.search(str(label or "").strip().lower().replace("_", "-"))
        if cadence:
            period = "weekly" if cadence[1] == "weekly" else "five_hour"
            return id, period
    return None


def _agy_pools(payload):
    groups = payload["command"]["data"]["groups"]
    if not isinstance(groups, list):
        raise ValueError("Antigravity quota did not contain a group list")
    candidates = {}
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        title = str(group.get("display_name") or group.get("name") or "").lower()
        for bucket in group["buckets"]:
            slot = _agy_slot(bucket) if isinstance(bucket, dict) else None
            if slot is None:
                continue
            id, period = slot
            if id.startswith("3p-"):
                pool = "3p"
            elif id.startswith("gemini-") or "gemini" in title:
                pool = "gemini"
            elif "claude" in title or "gpt" in title:
                pool = "3p"
            else:
                continue
            fraction = bucket.get("remaining_fraction")
            if fraction is None:
                fraction = bucket.get("remainingFraction")
            window = None
            if not bucket.get("disabled") and _valid_number(fraction, 1):
                window = _window(fraction * 100, bucket.get("reset_time"))
            primary = id == pool + ("-weekly" if period == "weekly" else "-5h")
            candidates.setdefault((pool, period), []).append((primary, window))
    pools = {}
    for (pool, period), windows in candidates.items():
        prefer_primary = any(primary for primary, _ in windows)
        usable = [window for primary, window in windows if primary == prefer_primary and window is not None]
        if usable:
            pools.setdefault(pool, {})[period] = min(usable, key=lambda window: window["left"])
    now = time.time()
    return {pool: _pool(slots, now) for pool, slots in pools.items()}


def _agy_models(command):
    lines = _capture(command, "models").splitlines()
    return _model_ids(line.split("\t", 1)[0].strip() for line in lines if "\t" in line)


def _agy(command):
    ids, pools, errors = [], {}, []
    # Each command signs in and waits for the service on its own, so run them side by side.
    with ThreadPoolExecutor(max_workers=2) as executor:
        listing = executor.submit(_agy_models, command)
        usage = executor.submit(_capture, command, "usage", "--json")
    try:
        ids = listing.result()
    except PROBE_ERRORS:
        pass
    if not ids:
        errors.append("Antigravity model listing unavailable")
    try:
        pools = _agy_pools(json.loads(usage.result()))
    except (*PROBE_ERRORS, KeyError, TypeError, ValueError):
        pass
    if len(pools) < 2:
        errors.append("Antigravity subscription quota unavailable for one or more pools")
    return ids, pools, errors


def _claude(_command):
    override = os.environ.get("AUTOSWARM_CLAUDE_QUOTA_FILE")
    if override is not None:
        sample = Path(override)
        if not sample.is_absolute() and not override.startswith(("~/", "~" + os.sep)):
            return [], {}, ["AUTOSWARM_CLAUDE_QUOTA_FILE must be an absolute path or start with ~/"]
    else:
        sample = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude") / "autoswarm-statusline.json"
    unavailable = [], {}, ["Claude Code subscription quota sample unavailable"]
    now = time.time()
    try:
        sample = sample.expanduser()
        modified = sample.stat().st_mtime
        if modified > now:
            return unavailable
        payload = json.loads(sample.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RuntimeError):
        return unavailable
    limits = payload.get("rate_limits") if isinstance(payload, dict) else None
    if not isinstance(limits, dict):
        return unavailable
    slots = {}
    for field, period in (("five_hour", "five_hour"), ("seven_day", "weekly")):
        value = limits.get(field)
        if not isinstance(value, dict) or not _valid_number(value.get("used_percentage"), 100):
            continue
        reset = _reset(value.get("resets_at"))
        if reset is not None and reset > now:
            slots[period] = _window(100 - value["used_percentage"], reset)
    if not slots:
        return unavailable
    return [], {"claude": _pool(slots, now, stale=now - modified > SAMPLE_AGE)}, []


READERS = {"codex": _codex, "agy": _agy, "claude": _claude}


def model_choices(config: dict, tool: str) -> dict:
    """Explicit Desk lookup, independent of dispatch enablement, quota and billing."""
    try:
        if tool == "agy":
            # Dispatch uses the full model ID, including any effort suffix.
            return {"models": [{"id": model} for model in _agy_models(providers.command_for(tool, config))]}
        if tool == "codex":
            with _codex_server(providers.command_for(tool, config)) as lines:
                return {"models": _codex_models(lines)}
        if tool == "claude":
            catalog = models.catalog(config, tool)
            listed = [_choice(item["id"], item["label"], item["efforts"]) for item in catalog["models"]
                      if MODEL_ID.fullmatch(item["id"])]
            if listed:
                return {"models": listed, "efforts": _model_ids(catalog["efforts"])}
        if tool in providers.EXTRA_TOOLS:
            catalog = models.catalog(config, tool)
            listed = []
            for item in catalog["models"]:
                # Cursor's grouped variants are complete launch IDs, not a separate effort flag.
                variants = item.get("variants", {})
                for key in list(variants.values()) or [item["id"]]:
                    if isinstance(key, str) and key.isprintable() and key.strip() and len(key) <= 512:
                        listed.append(_choice(key, item.get("label"), [] if variants else item.get("efforts", [])))
            return {"models": listed, "efforts": _model_ids(catalog.get("efforts", []))}
    except (*PROBE_ERRORS, AttributeError, TypeError, KeyError, ValueError):
        # Native failures can include stderr or local paths. Keep manual entry available.
        pass
    return {"models": []}


def _read_tool(config, tool):
    try:
        command = providers.command_for(tool, config)
    except SwarmError:
        return {"models": [], "pools": {}, "error": "Configured provider CLI unavailable", "unavailable": True}
    if tool in providers.EXTRA_TOOLS:
        from .quota_sources import lookup
        return lookup(config, tool, command)
    try:
        ids, pools, errors = READERS[tool](command)
    except PROBE_ERRORS:
        return {"models": [], "pools": {}, "error": "Provider dispatch probe failed"}
    return {"models": ids, "pools": pools, "error": "; ".join(errors)}


def stale(pool, now):
    # A slower concurrent query or catalog lookup can cross a reset or freshness deadline.
    return (pool.get("stale", False) or now - pool.get("observed_at", now) > SAMPLE_AGE
            or any(window and window.get("reset") is not None and window["reset"] <= now
                   for window in (pool.get("five_hour"), pool.get("weekly"), pool.get("monthly"))))


def covers(pool, model):
    """A provider-specific allowance cannot authorize a different route."""
    if "models" in pool:
        return model in pool["models"]
    if pool.get("default_only"):
        return False
    return not pool.get("prefix") or bool(model and model.startswith(pool["prefix"]))


def for_role(config, ready, role):
    inputs = read(config, ready)
    hermes = inputs.get("hermes", {}).get("pools", {}).get("hermes", {})
    if hermes.get("default_only"):
        # hermes usage queries its default provider. Only that active route is covered.
        try:
            entries = models.catalog(config, "hermes")["models"]
            hermes["models"] = [row["id"] for row in entries if row.get("default")]
            inputs["hermes"]["models"] = [row["id"] for row in entries]
        except (*PROBE_ERRORS, AttributeError, TypeError, ValueError, KeyError):
            hermes["models"] = []
    # Outside the Hermes scope check, only family matching needs a catalog.
    # Avoid creating scratch ACP sessions during quota-only refreshes.
    families = {m["tool"] for m in role["models"] if "family" in m and m["tool"] in providers.EXTRA_TOOLS}
    needed = [k for k in ready if k in families and not inputs.get(k, {}).get("unavailable")
              and not inputs.get(k, {}).get("models")]
    if needed:
        with ThreadPoolExecutor(max_workers=len(needed)) as executor:
            results = {k: executor.submit(model_choices, config, k) for k in needed}
            for key, result in results.items():
                inputs.setdefault(key, {})["models"] = [item["id"] for item in result.result()["models"]]
    return inputs


def read(config: dict, tools: list[str]) -> dict:
    """Return available model IDs, known windows in Unix seconds, and capped diagnostics per tool."""
    selected = list(dict.fromkeys(tools))
    if not selected:
        return {}
    with ThreadPoolExecutor(max_workers=len(selected)) as pool:
        results = {tool: pool.submit(_read_tool, config, tool) for tool in selected}
        return {tool: future.result() for tool, future in results.items()}
# Antigravity quota parsing follows the bucket conventions documented and used by
# Win-CodexBar v0.88.4, through the agent-workbench reader:
# https://github.com/nesszer/Win-CodexBar/blob/v0.88.4/rust/provider-groups/antigravity/src/providers/antigravity/quota_summary.rs
# https://github.com/nesszer/Win-CodexBar/blob/v0.88.4/LICENSE
#
# MIT License
#
# Copyright (c) 2025 Peter Steinberger
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
