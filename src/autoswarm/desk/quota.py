"""Desk quota checks and bounded, local-only token history."""
from __future__ import annotations

import json
import os
import time
from collections import Counter
from datetime import datetime, timedelta
from itertools import islice, repeat, zip_longest
from pathlib import Path

from .. import dispatch, dispatch_inputs, providers, quota_sources
from . import provider_usage


POOLS = tuple(providers.POOL_TO_TOOL.items())
QUOTA_SOURCES = {"codex": "codex_app_server", "agy": "antigravity_cli", "claude": "claude_status_line",
                 **{tool: quota_sources.SOURCES.get(tool, "unsupported") for tool in providers.EXTRA_TOOLS}}
USAGE_SOURCES = {"codex": "codex_rollouts", "agy": "antigravity_transcripts", "claude": "claude_project_logs"}
MARKERS = {"codex": b'"token_count"', "agy": b'"PLANNER_RESPONSE"', "claude": b'"usage"'}
MAX_ENTRIES = 20_000  # Per platform, including directory entries examined.
MAX_FILES = 384
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_BYTES = 32 * 1024 * 1024


def _window(value, duration_hours, now, stale):
    if value is None:
        return None
    reset = value.get("reset")
    if duration_hours is None:  # Billing months vary in length.
        return {**value, "percent_per_hour": None}
    elapsed = duration_hours - (reset - now) / 3600 if reset is not None and reset > now else 0
    # A very short observed interval makes the estimate sensitive to rounding.
    pace = (100 - value["left"]) / elapsed if not stale and elapsed >= 5 / 60 else None
    return {**value, "percent_per_hour": pace}


def _pool_record(settings, pool_id, tool, inputs, now):
    options = settings.get("tools", {}).get(tool)
    enabled = bool(options and options["enabled"])
    billing = options["billing"] if options else None
    sample = inputs.get(tool, {})
    pool = sample.get("pools", {}).get(pool_id, {})
    if options is None:
        status = "unconfigured"
    elif not enabled:
        status = "disabled"
    elif billing != "plan":
        status = "metered"
    else:
        status = dispatch._quota(settings, pool_id, sample, now)[0] or "available"
    limits = dispatch.stop_lines(settings, pool_id)
    stale = dispatch_inputs.stale(pool, now)
    return {"id": pool_id, "tool": tool, "billing": billing, "enabled": enabled, "status": status,
            "source": sample.get("source", QUOTA_SOURCES[tool]), "stale": stale, "error": sample.get("error", ""),
            "limits": limits, "observed_at": pool.get("observed_at"),
            "monthly": _window(pool.get("monthly"), None, now, stale),
            "five_hour": _window(pool.get("five_hour"), 5, now, stale),
            "weekly": _window(pool.get("weekly"), 7 * 24, now, stale)}


class _Scan:
    def __init__(self):
        self.entries = MAX_ENTRIES
        self.partial = False

    def list(self, path):
        try:
            with os.scandir(path) as entries:
                for item in entries:
                    if self.entries == 0:
                        self.partial = True
                        break
                    self.entries -= 1
                    yield item
        except FileNotFoundError:
            pass  # A platform may never have been used on this machine.
        except OSError:
            self.partial = True

    def jsonl(self, roots, prefix="", skip=()):
        remaining = list(roots)
        while remaining and self.entries:
            for item in self.list(remaining.pop()):
                try:
                    if item.is_dir(follow_symlinks=False):
                        if Path(item.path) not in skip:
                            remaining.append(item.path)
                    elif item.name.startswith(prefix) and item.name.endswith(".jsonl") and item.is_file(follow_symlinks=False):
                        yield Path(item.path)
                except OSError:
                    self.partial = True
        self.partial |= bool(remaining)


def _paths(tool, home, days, scan):
    if tool == "codex":
        root = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser()
        sessions = root / "sessions"
        dated = {sessions / day.strftime("%Y/%m/%d"): day for day in reversed(days)}
        # Check the native day folders before walking older sessions and the archive.
        batches = [zip(scan.jsonl([folder], "rollout-"), repeat(day)) for folder, day in dated.items()]
        for row in zip_longest(*batches):
            yield from (entry for entry in row if entry is not None)
        dates = {day.isoformat(): day for day in days}
        for path in scan.jsonl([root / "archived_sessions", sessions], "rollout-", skip=dated):
            # Archived rollouts keep their original date in the filename.
            yield path, dates.get(path.name.removeprefix("rollout-")[:10])
    elif tool == "claude":
        root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude").expanduser()
        for path in scan.jsonl([root / "projects"]):
            yield path, None
    else:
        root = Path(os.environ.get("GEMINI_HOME") or home / ".gemini").expanduser()
        for client in ("antigravity-cli", "antigravity"):
            for item in scan.list(root / client / "brain"):
                try:
                    if item.is_dir(follow_symlinks=False):
                        yield Path(item.path) / ".system_generated" / "logs" / "transcript.jsonl", None
                except OSError:
                    scan.partial = True


def _recent_files(tool, home, days, start, scan):
    newest_by_date = {day: [] for day in reversed(days)}
    for path, day_hint in _paths(tool, home, days, scan):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        except OSError:
            scan.partial = True
            continue
        if day_hint is None and stat.st_mtime < start:
            continue
        day = day_hint or min(datetime.fromtimestamp(stat.st_mtime).date(), days[-1])
        newest_by_date[day].append((path, stat))

    groups = [sorted(group, key=lambda entry: entry[1].st_mtime_ns, reverse=True)
              for group in newest_by_date.values() if group]
    interleaved = (entry for row in zip_longest(*groups) for entry in row if entry is not None)
    files = list(islice(interleaved, MAX_FILES + 1))
    scan.partial |= len(files) > MAX_FILES
    return files[:MAX_FILES], min(len(groups), MAX_FILES)


def _token_total(value, *keys):
    if not isinstance(value, dict) or not any(key in value for key in keys):
        return None
    counts = [value.get(key, 0) for key in keys]
    if any(type(count) is not int or count < 0 for count in counts):
        raise ValueError("Invalid token count")
    return sum(counts)


def _usage_event(tool, path, row):
    if tool == "codex":
        payload = row.get("payload") or {}
        if payload.get("type") != "token_count":
            return None
        info = payload.get("info") or {}
        cumulative = (info.get("total_token_usage") or {}).get("total_tokens")
        # Codex input_tokens already includes cached input.
        tokens = _token_total(info.get("last_token_usage"), "input_tokens", "output_tokens")
        identity = (path.name, cumulative) if type(cumulative) is int and cumulative >= 0 else None
    elif tool == "claude":
        if row.get("type") != "assistant":
            return None
        message = row.get("message") or {}
        tokens = _token_total(message.get("usage"), "input_tokens", "cache_creation_input_tokens",
                              "cache_read_input_tokens", "output_tokens")
        identity = message.get("id") if isinstance(message.get("id"), str) else None
    else:
        if row.get("type") != "PLANNER_RESPONSE":
            return None
        tokens = _token_total(row, "input_tokens", "cache_read_tokens", "output_tokens")
        step = row.get("step_index")
        identity = (path.parents[2].name, step) if type(step) in (int, str) else None
    return (identity, tokens) if tokens is not None else None


def _read_usage(tool, home, days, now):
    scan, used = _Scan(), 0
    start = datetime.combine(days[0], datetime.min.time()).timestamp()
    replies = {}
    files, first_round = _recent_files(tool, home, days, start, scan)
    for index, (path, stat) in enumerate(files):
        # Reserve space for a file from every available day before reading more from busy days.
        limit = MAX_BYTES // first_round if index < first_round else MAX_FILE_BYTES
        length = min(limit, MAX_FILE_BYTES, MAX_BYTES - used, stat.st_size)
        offset = stat.st_size - length
        scan.partial |= offset > 0
        if not length:
            if used >= MAX_BYTES:
                break
            continue
        try:
            with path.open("rb") as stream:
                boundary = False
                if offset:
                    stream.seek(offset - 1)
                    boundary = stream.read(1) != b"\n"
                data = stream.read(length)
        except OSError:
            scan.partial = True
            continue
        used += len(data)
        scan.partial |= len(data) != length
        if boundary:
            data = data.partition(b"\n")[2]
        for index, line in enumerate(data.splitlines()):
            if MARKERS[tool] not in line:
                continue
            try:
                row = json.loads(line)
                event = _usage_event(tool, path, row)
                if event is None:
                    continue
                stamp = dispatch_inputs._reset(row.get("created_at") or row.get("timestamp"))
                if stamp is None:
                    scan.partial = True
                    continue
                if start <= stamp <= now:
                    identity, tokens = event
                    key = identity if identity is not None else (path, index)
                    replies[key] = max(replies.get(key, (0, 0)), (stamp, tokens))
            except (ValueError, AttributeError, TypeError):
                scan.partial = True

    totals = Counter()
    for stamp, tokens in replies.values():
        totals[datetime.fromtimestamp(stamp).date()] += tokens
    finished = [totals[day] for day in days[:-1] if day in totals]
    rate_days = len(finished) if len(finished) >= 2 and not scan.partial else 0
    return {"tool": tool, "source": USAGE_SOURCES[tool],
            "status": "partial" if scan.partial else "available" if totals else "no_data",
            "daily": [{"date": day.isoformat(), "tokens": totals.get(day)} for day in days],
            "total_tokens": sum(totals.values()) if totals else None, "rate_days": rate_days,
            "tokens_per_day": sum(finished) / rate_days if rate_days else None}


def _to_check(settings):
    tools = settings.get("tools", {})
    return [tool for tool in QUOTA_SOURCES if tools.get(tool, {}).get("enabled") and tools[tool]["billing"] == "plan"]


def _pools(settings, inputs, now, only=None):
    return [_pool_record(settings, pool, tool, inputs, now) for pool, tool in POOLS if only in (None, tool)]


def _report(records, config, settings, inputs):
    now = time.time()
    today = datetime.fromtimestamp(now).date()
    days = [today - timedelta(days=age) for age in range(6, -1, -1)]
    home = Path.home()
    return {"checked_at": now, "pools": _pools(settings, inputs, now),
            "usage": [_read_usage(tool, home, days, now) for tool in USAGE_SOURCES] +
                     [provider_usage.read(tool, home, days, now, autoswarm_home=records.home, config=config) for tool in providers.EXTRA_TOOLS]}


def overview(records):
    """Report dispatch quota and logged tokens under the local native profiles."""
    config = records.config()
    settings = config.get("dispatch", {})
    enabled = _to_check(settings)
    return _report(records, config, settings, dispatch_inputs.read(config, enabled) if enabled else {})


def local(records):
    """The same report without asking any provider; `checking` lists the tools left for `check`."""
    config = records.config()
    settings = config.get("dispatch", {})
    return {**_report(records, config, settings, {}), "checking": _to_check(settings)}


def check(records, tool):
    """One tool's pools, so that a slow provider does not hold back the others."""
    config = records.config()
    settings = config.get("dispatch", {})
    inputs = dispatch_inputs.read(config, [tool]) if tool in _to_check(settings) else {}
    now = time.time()
    return {"checked_at": now, "pools": _pools(settings, inputs, now, only=tool)}
