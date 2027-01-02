"""Bounded, read-only daily totals from the agents' native usage records."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
from collections import Counter
from contextlib import closing
from datetime import datetime
from fnmatch import fnmatchcase
from functools import lru_cache
from hashlib import blake2b
from itertools import islice, zip_longest
from pathlib import Path

from ..dispatch_inputs import _reset
from .native_calls import _database, _roots


SOURCES = {
    "opencode": "opencode_sessions",
    "cursor": "cursor_session_store",
    "copilot": "copilot_events",
    "muse": "muse_session_logs",
    "codebuddy": "codebuddy_project_logs",
    "hermes": "hermes_agent_logs",
    "nanobot": "nanobot_usage_db",
    "dsh": "dsh_session_logs",
    "grok": "grok_session_updates",
    "kimi": "kimi_wire_logs",
    "jiuwen": "jiuwen_history",
}
DETAILS = {
    "cursor": "cursor_no_local_token_usage",
    "hermes": "hermes_call_logs_only",
}
MARKERS = {
    "codebuddy": (b'usage',),
    "copilot": (b'session.usage_record',),
    "dsh": (b'assistant/message', b'assistant/attempt', b'compaction/summary', b'session/end-seed', b'"isSeeded"', b'"seedLength"'),
    "grok": (b'turn_completed',),
    "hermes": (b'API call #',),
    "jiuwen": (b'chat.usage_summary',),
    "kimi": (b'usage.record', b'step.begin', b'step.end', b'StatusUpdate'),
    "muse": (b'model_completed',),
    "opencode": (b'tokens',),
}

DSH_FILENAME = re.compile(r"session(?:\.v(\d+))?\.jsonl(?:\.zstd)?\Z")
HERMES_CALL = re.compile(
    rb"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) .*?\bagent\.(?:conversation_loop|turn_usage): "
    rb"API call #\d+: model=\S+(?: provider=\S+)? in=(\d+) out=(\d+)(?: total=(\d+))?\b"
)
MAX_DB_ROWS = 20_000
MAX_DB_BYTES = 32 * 1024 * 1024
MAX_FILE_EVENTS = 4096
MAX_EVENTS = 50_000


def _configured(variable, default):
    value = os.environ.get(variable, "").strip()
    return Path(os.path.expandvars(value)).expanduser() if value else default


def _match(scan, root, *parts, directory=False):
    """Visit exact native layout depths, ignoring directory links within the profile."""
    if not parts:
        return
    name, *rest = parts
    is_directory = bool(rest) or directory
    for entry in scan.list(root):
        if not fnmatchcase(entry.name, name):
            continue
        try:
            attributes = entry.stat(follow_symlinks=False)
        except OSError:
            scan.partial = True
            continue
        if getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue  # Includes Windows junctions.
        is_expected_type = stat.S_ISDIR if is_directory else stat.S_ISREG
        if not is_expected_type(attributes.st_mode):
            continue
        path = Path(entry.path)
        if rest:
            yield from _match(scan, path, *rest, directory=directory)
        else:
            yield path


def _jiuwen_history(scan, folder, legacy):
    choices = {path.name: path for path in _match(scan, folder, "history.json*")}
    preferred = ("history.json", "history.jsonl") if legacy else ("history.jsonl", "history.json")
    for name in preferred:
        if name in choices:
            yield choices[name]
            break


def _locations(tool, home, autoswarm_home, scan):
    if tool in {"codebuddy", "copilot", "grok", "kimi", "dsh"}:
        variable, default = {
            "codebuddy": ("CODEBUDDY_CONFIG_DIR", ".codebuddy"),
            "copilot": ("COPILOT_HOME", ".copilot"),
            "grok": ("GROK_HOME", ".grok"),
            "kimi": ("KIMI_CODE_HOME", ".kimi-code"),
            "dsh": ("DSH_HOME", ".dsh"),
        }[tool]
        for root in _roots(variable, home / default):
            root = root.expanduser()
            if tool == "codebuddy":
                yield from _match(scan, root, "projects", "*", "*.jsonl")
                yield from _match(scan, root, "projects", "*", "*", "subagents", "*.jsonl")
            elif tool == "copilot":
                yield from _match(scan, root, "session-state", "*", "events.jsonl")
            elif tool == "grok":
                yield from _match(scan, root, "sessions", "*", "*", "updates.jsonl")
            elif tool == "kimi":
                yield from _match(scan, root, "sessions", "*", "*", "agents", "*", "wire.jsonl")
            else:
                for folder in _match(scan, root, "sessions", "*", "*", directory=True):
                    logs = []
                    for path in _match(scan, folder, "session*.jsonl*"):
                        if match := DSH_FILENAME.fullmatch(path.name):
                            logs.append((int(match[1] or 0), path.suffix != ".zstd", path))
                    if logs:
                        yield max(logs)[2]  # The highest migrated generation owns the events.
        if tool == "kimi":
            legacy = _configured("KIMI_SHARE_DIR", home / ".kimi")
            yield from _match(scan, legacy, "sessions", "*", "*", "wire.jsonl")
    elif tool == "muse":
        roots = [_configured("XDG_DATA_HOME", home / ".local/share"), home / ".local/share"]
        roots += [Path(os.environ[key]) for key in ("LOCALAPPDATA", "APPDATA") if os.environ.get(key)]
        homes = [base for base in (autoswarm_home, os.environ.get("AUTOSWARM_HOME")) if base]
        for base in dict.fromkeys(map(Path, homes)):
            roots += list(_match(scan, base, "native-profiles", "*", "data", directory=True))
        for root in dict.fromkeys(roots):
            sessions = _match(scan, root, "muse", "sessions", "*", "*", "*", "*", directory=True)
            for session in sessions:
                todo = [session]
                while todo and scan.entries:
                    current = todo.pop()
                    yield from _match(scan, current, "session.jsonl")
                    todo.extend(_match(scan, current, "subagent", "*", directory=True))
                scan.partial |= bool(todo)
    elif tool == "jiuwen":
        root = _configured("JIUWENSWARM_DATA_DIR", home / ".jiuwenswarm")
        legacy = os.environ.get("JIUWENSWARM_USE_LEGACY_HISTORY_JSON", "").strip().lower() in {"1", "true", "yes", "on"}
        for folder in _match(scan, root, "agent", "sessions", "*", directory=True):
            yield from _jiuwen_history(scan, folder, legacy)
            for child in _match(scan, folder, "subagents", "*", directory=True):
                yield from _jiuwen_history(scan, child, legacy)
    elif tool == "hermes":
        default = Path(os.environ["LOCALAPPDATA"]) / "hermes" if os.name == "nt" and os.environ.get("LOCALAPPDATA") else home / ".hermes"
        root = _configured("HERMES_HOME", default)
        for path in _match(scan, root, "logs", "agent.log*"):
            if path.name == "agent.log" or path.name.removeprefix("agent.log.").isdigit():
                yield path
    elif tool == "opencode":
        root = _configured("XDG_DATA_HOME", home / ".local/share")
        yield from _match(scan, root, "opencode", "storage", "message", "*", "*.json")


def _recent(paths, days, start, scan, max_files):
    by_day = {day: [] for day in reversed(days)}
    seen = set()
    for path in paths:
        try:
            info = path.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue  # Native log rotated while the directory was being read.
        except OSError:
            scan.partial = True
            continue
        if not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_mtime < start:
            continue
        identity = (info.st_dev, info.st_ino) if info.st_ino else path
        if identity in seen:
            continue
        seen.add(identity)
        day = min(datetime.fromtimestamp(info.st_mtime).date(), days[-1])
        by_day[day].append((path, info))
    groups = [sorted(items, key=lambda pair: (-pair[1].st_mtime_ns, str(pair[0]))) for items in by_day.values() if items]
    recent = [item for row in islice(zip_longest(*groups), max_files + 1) for item in row if item]
    scan.partial |= len(recent) > max_files
    return recent[:max_files]


def _object(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("Expected an object in the native usage record")
    return value


def _count(values, *keys):
    counts = [values[key] for key in keys if values.get(key) is not None]
    if any(type(n) is not int or n < 0 for n in counts):
        raise ValueError("Invalid native token count")
    return sum(counts) if counts else None


def _scaled(value, divisor):
    return _reset(value / divisor) if type(value) in (int, float) else None


def _id(*choices):
    return next((v for v in choices if type(v) is int or isinstance(v, str) and 0 < len(v) <= 512), None)


def _opencode_event(row, modern, stamp=None):
    tokens = _object(row.get("tokens"))
    base = _count(tokens, "input", "output")
    cache = _count(_object(tokens.get("cache")), "read", "write") or 0
    reasoning = _count(tokens, "reasoning") or 0
    total = _count(tokens, "total")
    if base is not None:
        base += cache
        # V2 stores visible output and separate reasoning. V1 output was inclusive in
        # older releases; its recorded total can disambiguate the two layouts.
        if total in (base, base + reasoning):
            base = total
        elif modern:
            base += reasoning
    else:
        base = total
    stamp = stamp or _scaled(_object(row.get("time")).get("created"), 1000)
    return base, stamp, _id(row.get("id"))


def _log_event(tool, row):
    """Yield (count, actual event time, stable record identity) when a record has its own usage."""
    kind = row.get("type")
    if tool == "copilot" and kind == "session.usage_record":
        data = _object(row.get("data"))
        usage = _object(data.get("usage"))
        # inputTokens includes cache reads and writes.
        identifier = _id(usage.get("apiCallId"), _object(usage.get("accounting")).get("usageId"), row.get("id"))
        yield _count(usage, "inputTokens", "outputTokens"), _reset(row.get("timestamp")), identifier
    elif tool == "codebuddy" and kind in {"message", "function_call", "reasoning", "assistant"}:
        if row.get("role") == "user":
            return
        message = _object(row.get("message"))
        provider = _object(row.get("providerData"))
        usage = _object(message.get("usage"))
        total = _count(usage, "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        if total is None:
            # The newer providerData envelope reports the inclusive input count.
            total = _count(_object(provider.get("usage")), "inputTokens", "outputTokens")
        when = row.get("timestamp")
        identifier = _id(provider.get("messageId"), message.get("id"), row.get("id"))
        yield total, _scaled(when, 1000) if type(when) in (int, float) else _reset(when), identifier
    elif tool == "dsh" and kind in {"assistant/message", "assistant/attempt", "compaction/summary"}:
        data = _object(row.get("data"))
        usage = _object(data.get("usage"))
        if not usage and kind != "compaction/summary":
            for record in reversed(data.get("stream") or ()):
                record = _object(record)
                chunk = _object(record.get("chunk"))
                if record.get("type") == "chunk" and chunk.get("type") == "usage":
                    usage = _object(chunk.get("usage"))
                    break
        total = _count(usage, "totalTokens")
        if total is None:
            total = _count(usage, "inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")
        yield total, _scaled(row.get("time"), 1000), _id(row.get("seq"))
    elif tool == "grok":
        update = _object(_object(row.get("params")).get("update"))
        if update.get("sessionUpdate") == "turn_completed":
            usage = _object(update.get("usage"))
            # Only completion usage; usage_update.totalTokens is the context occupancy.
            total = _count(usage, "inputTokens", "outputTokens")
            if total is None:
                total = _count(usage, "totalTokens")
            when = _scaled(row.get("timestamp_us"), 1_000_000) or _reset(row.get("timestamp"))
            identifier = _id(update.get("turnId"), update.get("turn_id"), row.get("id"))
            yield total, when, identifier if identifier is not None else (when, total)
    elif tool == "jiuwen" and row.get("event_type") == "chat.usage_summary":
        usage = _object(row.get("usage"))
        total = _count(usage, "input_tokens", "output_tokens")
        if total is None:
            total = _count(usage, "total_tokens")
        # Member events may share the turn ID; preserve their independent accounting.
        yield total, _reset(row.get("timestamp")), _id(row.get("id"), row.get("event_id"))
    elif tool == "muse":
        if "retained_frame" in row:
            for child in row.get("children", ()):
                yield from _log_event(tool, _object(json.loads(_object(child)["record_json"])))
        elif row.get("payload_type") == "runtime.session":
            payload = _object(row.get("payload"))
            event = _object(payload.get("event"))
            if payload.get("kind") == "run" and event.get("kind") == "model_completed":
                usage = _object(event.get("usage"))
                total = _count(usage, "input_tokens", "output_tokens")
                yield total, _scaled(row.get("recorded_at"), 1_000_000), _id(payload.get("source_run_record_id"), row.get("id"))
    elif tool == "opencode" and row.get("role") == "assistant":
        yield _opencode_event(row, modern=False)
    elif tool == "kimi" and _object(row.get("message")).get("type") == "StatusUpdate":
        payload = _object(row["message"].get("payload"))
        usage = _object(payload.get("token_usage"))
        total = _count(usage, "input_other", "input_cache_read", "input_cache_creation", "output")
        yield total, _reset(row.get("timestamp")), _id(payload.get("message_id"))


def _kimi_events(row, pending, agent_hint):
    """Wire 1.4 records usage after step.end, 1.5 can record it before step.end."""
    kind = row.get("type")
    agent = _id(row.get("agentId")) or agent_hint
    keys = ("inputOther", "inputCacheRead", "inputCacheCreation", "output")
    stamp = _scaled(row.get("time"), 1000)
    if kind == "usage.record":
        usage = _object(row.get("usage"))
        buckets = tuple(usage.get(key, 0) for key in keys)
        count = _count(usage, *keys)
        scope = _id(row.get("usageScope"))
        if scope == "turn":
            if pending.get(agent) == ("step", stamp, buckets):
                pending.pop(agent)
                return
            pending[agent] = ("usage", stamp, buckets)
        # Forks preserve the original records, but usage.record has no request ID.
        yield count, stamp, ("usage", agent, _id(row.get("model")), scope, stamp, buckets)
    elif kind == "context.append_loop_event":
        event = _object(row.get("event"))
        if event.get("type") == "step.begin":
            pending.pop(agent, None)
        elif event.get("type") == "step.end":
            usage = _object(event.get("usage"))
            buckets = tuple(usage.get(key, 0) for key in keys)
            prior = pending.pop(agent, None)
            if prior is None or prior[0] != "usage" or prior[2] != buckets:
                pending[agent] = ("step", stamp, buckets)
                identifier = _id(event.get("messageId")) or ("step", agent, stamp, buckets)
                yield _count(usage, *keys), stamp, identifier
    else:
        yield from _log_event("kimi", row)


def _hermes_event(line):
    match = HERMES_CALL.match(line)
    if match:
        stamp, prompt, output, total = match.groups()
        when = datetime.fromisoformat(stamp.decode("ascii").replace(",", ".")).timestamp()
        tokens = int(total) if total is not None else int(prompt) + int(output)
        return tokens, when, blake2b(line, digest_size=16).digest()
    return None


def _zstd_data(path, limit):
    from compression import zstd
    try:
        with zstd.open(path, "rb") as stream:
            data = stream.read(limit + 1)
    except zstd.ZstdError as error:
        raise ValueError("Invalid compressed session") from error
    partial = len(data) > limit
    return data[:limit].rpartition(b"\n")[0] if partial else data, partial


@lru_cache(maxsize=16)
def _file_events(tool, path, signature, limit):
    """Cache counts only. The native transcript and model output are never retained."""
    size = signature[2]
    if path.suffix == ".zstd":
        raw, partial = _zstd_data(path, limit)
    else:
        offset = max(0, size - limit)
        partial = bool(offset)
        if offset and path.suffix == ".json":
            return (), True  # Legacy JSON records need their complete document.
        with path.open("rb") as stream:
            if offset:
                stream.seek(offset - 1)
            boundary = bool(offset) and stream.read(1) != b"\n"
            raw = stream.read(limit)
        partial |= len(raw) != min(limit, size)
        if boundary:
            raw = raw.partition(b"\n")[2]

    if tool == "jiuwen" and path.suffix == ".json":
        try:
            records = json.loads(raw)
        except (ValueError, RecursionError):
            return (), True
        if not isinstance(records, list):
            return (), True
        # A legacy history is one JSON array rather than JSONL.
        values = []
        for item in records:
            try:
                values.extend(_log_event(tool, _object(item)))
            except (TypeError, ValueError, OverflowError):
                partial = True
            if len(values) >= MAX_FILE_EVENTS:
                return tuple(values), True
        return tuple(values), partial

    events = []
    pending = {}
    dsh_seeded = False
    dsh_seed_length = 0
    lines = (raw,) if path.suffix == ".json" else raw.splitlines()
    for line in lines:
        if not any(marker in line for marker in MARKERS[tool]):
            continue
        try:
            if tool == "hermes":
                if event := _hermes_event(line):
                    events.append(event)
            else:
                row = _object(json.loads(line))
                if tool == "kimi":
                    events.extend(_kimi_events(row, pending, path.parent.name.removeprefix("subagent-")))
                elif tool == "dsh" and row.get("type") == "session":
                    dsh_seeded = row.get("isSeeded") is True
                    dsh_seed_length = _count(row, "seedLength") or 0
                elif tool == "dsh" and row.get("type") == "session/end-seed":
                    if _object(row.get("data")).get("inherited") is True:
                        events.clear()
                        dsh_seeded = False
                elif not dsh_seed_length or (type(row.get("seq")) is int and row["seq"] >= dsh_seed_length):
                    events.extend(_log_event(tool, row))
        except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError):
            partial = True
        if len(events) >= MAX_FILE_EVENTS:
            partial = True
            break
    # A capped or torn seeded log without its cut contains only inherited usage
    # as far as we can establish. Do not count the parent's calls again.
    return ((), True) if dsh_seeded else (tuple(events), partial)


def _database_events(db, tool, start, now, scan):
    bounds = (int(start * 1000), int(now * 1000), MAX_DB_ROWS + 1)
    if tool == "nanobot":
        columns = {row[1] for row in db.execute("PRAGMA table_info(llm_calls)")}
        reported = "reported_tokens" if "reported_tokens" in columns else "NULL"
        estimated = "estimated_tokens" if "estimated_tokens" in columns else "NULL"
        query = f"""SELECT started_at_ms, input_tokens, output_tokens, total_tokens, {reported}, {estimated}
                    FROM llm_calls WHERE started_at_ms BETWEEN ? AND ? ORDER BY started_at_ms DESC LIMIT ?"""
        for index, row in enumerate(db.execute(query, bounds)):
            if index == MAX_DB_ROWS:
                scan.partial = True
                break
            stamp, in_tokens, out_tokens, total, supplied, inferred = row
            if inferred is not None and inferred != 0:
                scan.partial = True
                # reported_tokens is the provider portion when both counts exist.
                if type(supplied) is int and supplied > 0:
                    yield supplied, _scaled(stamp, 1000), None
                continue
            try:
                count = _count({"total": total}, "total")
                if count is None:
                    count = _count({"input": in_tokens, "output": out_tokens}, "input", "output")
                if count is None:
                    scan.partial = True
                else:
                    yield count, _scaled(stamp, 1000), None
            except (ValueError, OverflowError):
                scan.partial = True
        return

    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not tables.intersection({"message", "session_message"}):
        scan.partial = True
    bytes_reviewed = 0
    for table in ("session_message", "message"):
        if table not in tables:
            continue
        modern = table == "session_message"
        kind_filter = "AND type IN ('assistant', 'compaction')" if modern else ""
        # Select usage near the root, outside of turn or part content. SQLite does not
        # send any message text to this reader, and malformed JSON skips one row.
        query = f"""WITH recent AS (
                        SELECT id, time_created, data, length(CAST(data AS BLOB)) AS body_bytes
                        FROM {table} WHERE time_created BETWEEN ? AND ? {kind_filter}
                        ORDER BY time_created DESC LIMIT ?
                    )
                    SELECT id, time_created, body_bytes,
                        CASE WHEN body_bytes <= 4194304 AND json_valid(data) THEN
                            json_extract(data, '$.tokens') END,
                        CASE WHEN body_bytes <= 4194304 AND json_valid(data) THEN
                            json_extract(data, '$.role') END,
                        body_bytes <= 4194304 AND json_valid(data)
                    FROM recent"""
        for index, row in enumerate(db.execute(query, bounds)):
            if index == MAX_DB_ROWS:
                scan.partial = True
                break
            identifier, stamp, size, encoded, role, valid = row
            bytes_reviewed += min(size or 0, 4 * 1024 * 1024)
            if bytes_reviewed > MAX_DB_BYTES:
                scan.partial = True
                return
            if not valid:
                scan.partial = True
                continue
            if not modern and role != "assistant":
                continue
            if encoded is None:
                continue
            try:
                yield _opencode_event({"tokens": json.loads(encoded), "id": identifier}, modern, _scaled(stamp, 1000))
            except (TypeError, ValueError, OverflowError, RecursionError):
                scan.partial = True


def _nanobot_root(home, config):
    # nanobot_bridge passes --config to nanobot.config.loader.set_config_path;
    # Nanobot places the usage ledger beside this file.
    native = (config or {}).get("providers", {}).get("nanobot", {})
    command, args = native.get("command", []), native.get("args", [])
    words = [*command[1:], *args] if isinstance(command, list) and isinstance(args, list) else []
    root = home / ".nanobot"
    for index, word in enumerate(words):
        if not isinstance(word, str):
            continue
        flag, separation, value = word.partition("=")
        if flag not in {"--config", "-c"}:
            continue
        if not separation:
            value = words[index + 1] if index + 1 < len(words) else None
        if isinstance(value, str) and value:
            root = Path(value).expanduser().parent
    return root


def _db_rows(tool, home, scan, start, now, config):
    if tool == "opencode":
        path = _configured("XDG_DATA_HOME", home / ".local/share") / "opencode/opencode.db"
    else:
        path = _nanobot_root(home, config) / "llm_usage.sqlite3"
    try:
        if not stat.S_ISREG(path.stat(follow_symlinks=False).st_mode):
            return
    except FileNotFoundError:
        return
    except OSError:
        scan.partial = True
        return
    try:
        with closing(_database(path)) as database:
            ticks = 0

            def bounded():
                nonlocal ticks
                ticks += 1
                return ticks >= 2000

            database.set_progress_handler(bounded, 1000)
            yield from _database_events(database, tool, start, now, scan)
    except (sqlite3.Error, OSError):
        scan.partial = True


def read(tool, home, days, now, *, autoswarm_home=None, config=None):
    """Return one Desk usage row without starting any CLI or changing native files."""
    from .quota import MAX_BYTES, MAX_FILE_BYTES, MAX_FILES, _Scan

    scan = _Scan()
    start = datetime.combine(days[0], datetime.min.time()).timestamp()
    replies = {}
    detail = DETAILS.get(tool, "")

    def add(tokens, stamp, key):
        if tokens is None:
            return
        if stamp is None:
            scan.partial = True
        elif start <= stamp <= now:
            original = replies.get(key)
            if original is None:
                replies[key] = (stamp, tokens)
            elif tool != "opencode" and original[1] != tokens:
                # A stream can write a more complete usage snapshot for the same response.
                replies[key] = (min(stamp, original[0]), max(tokens, original[1]))

    if tool in ("opencode", "nanobot"):
        for index, (tokens, stamp, identity) in enumerate(_db_rows(tool, home, scan, start, now, config)):
            add(tokens, stamp, identity if identity is not None else ("db", index))

    if tool in MARKERS:
        used = 0
        files = _recent(_locations(tool, home, autoswarm_home, scan), days, start, scan, MAX_FILES)
        for path, info in files:
            if used == MAX_BYTES or len(replies) >= MAX_EVENTS:
                scan.partial = True
                break
            length = min(MAX_FILE_BYTES, MAX_BYTES - used)
            used += length if path.suffix == ".zstd" else min(length, info.st_size)
            signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
            try:
                events, partial = _file_events(tool, path, signature, length)
            except ImportError:
                detail = "dsh_compressed_logs_require_python_314"
                scan.partial = True
                continue
            except (OSError, EOFError, ValueError):
                scan.partial = True
                continue
            scan.partial |= partial
            for index, (tokens, stamp, identity) in enumerate(events):
                # Native sequence or turn IDs belong to one session.
                if identity is not None and tool in {"grok", "dsh", "jiuwen"}:
                    parent = path.parent
                    if tool == "jiuwen" and parent.parent.name == "subagents":
                        parent = parent.parent.parent
                    identity = (parent.name, identity)
                add(tokens, stamp, identity if identity is not None else (path, index))

    totals = Counter()
    for stamp, count in replies.values():
        totals[datetime.fromtimestamp(stamp).date()] += count

    if tool == "cursor":
        status = "unsupported"
    elif scan.partial or (tool == "hermes" and totals):
        status = "partial"
    elif totals:
        status = "available"
    else:
        status = "no_data"
    finished = [totals[day] for day in days[:-1] if day in totals]
    rate_days = len(finished) if len(finished) >= 2 and status == "available" else 0
    return {
        "tool": tool, "source": SOURCES[tool], "status": status, "detail": detail,
        "daily": [{"date": day.isoformat(), "tokens": totals.get(day)} for day in days],
        "total_tokens": sum(totals.values()) if totals else None,
        "rate_days": rate_days, "tokens_per_day": sum(finished) / rate_days if rate_days else None,
    }
