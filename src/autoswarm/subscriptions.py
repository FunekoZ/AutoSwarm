"""Read additional subscription balances through the providers' own CLIs."""
from __future__ import annotations

import http.client
import json
import os
import queue
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import models, platform

SOURCES = {"copilot": "copilot-sdk", "kimi": "kimi-kap"}
LABELS = {"copilot": "GitHub Copilot", "kimi": "Kimi Code"}
TIMEOUT = 12
MAX_REPLY = 1024 * 1024
KIMI_PROVIDER = "managed:kimi-code"
KIMI_BASE_URLS = {"https://api.kimi.com/coding/v1", "https://api.kimi.ai/coding/v1"}
KIMI_WINDOWS = {"limit5h": "five_hour", "limit7d": "weekly", "monthTotal": "monthly"}


@contextmanager
def _probe(command, *, stdin=subprocess.DEVNULL, env=None):
    from .dispatch_inputs import _stop_probe

    environment = {key: value for key, value in os.environ.items() if key not in models.IDENTITY}
    environment.update(env or {})
    with subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=environment, **platform.detached_options()) as process:
        try:
            yield process, time.monotonic() + TIMEOUT
        finally:
            _stop_probe(process)


def _receive(stream, decode, deadline):
    """Pipe I/O on Windows has no select() deadline."""
    results = queue.Queue(1)

    def receive():
        try:
            results.put((decode(stream), None))
        except (OSError, ValueError) as error:
            results.put((None, error))

    threading.Thread(target=receive, daemon=True).start()
    try:
        result, error = results.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty:
        raise TimeoutError("Subscription CLI timed out") from None
    if error is not None:
        raise error
    return result


def _frame(stream):
    length = None
    for _ in range(8):
        line = stream.readline(1024)
        if line == b"\r\n" and length is not None:
            return json.loads(stream.read(length))
        if not line.endswith(b"\r\n"):
            break
        name, separator, value = line.partition(b":")
        if separator and name.lower() == b"content-length" and length is None:
            length = int(value)
            if not 0 < length <= MAX_REPLY:
                break
    raise ValueError("Invalid Copilot RPC frame")


def _rpc(process, deadline, request_id, method, params):
    data = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}).encode()
    process.stdin.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
    process.stdin.flush()
    while time.monotonic() < deadline:
        answer = _receive(process.stdout, _frame, deadline)
        if isinstance(answer, dict) and answer.get("id") == request_id and "method" not in answer:
            return _object(answer.get("result")) if "error" not in answer else {}
    raise TimeoutError("Copilot RPC timed out")


def _object(value):
    return value if isinstance(value, dict) else {}


def _fresh_window(left, reset, now):
    from .dispatch_inputs import _valid_number, _window

    if _valid_number(left, 100):
        window = _window(left, reset)
        if window["reset"] is not None and window["reset"] > now:
            return window
    return None


def _pool(windows, now, **fields):
    from .dispatch_inputs import _pool as dispatch_pool

    return {**dispatch_pool(windows, now), "monthly": windows.get("monthly"), **fields}


def _copilot(command):
    home = Path(os.environ["COPILOT_HOME"]).expanduser() if os.environ.get("COPILOT_HOME") else Path.home() / ".copilot"
    offline = os.environ.get("COPILOT_OFFLINE", "").lower() in {"1", "true", "yes", "on"}
    # Don't read providers.json: the file can also contain API credentials.
    if (offline or os.environ.get("COPILOT_PROVIDER_BASE_URL") or os.environ.get("COPILOT_PROVIDERS_CONFIG")
            or (home / "providers.json").exists()):
        return {}, ["GitHub Copilot subscription quota does not cover a custom provider"]
    with _probe([*command, "--headless", "--no-auto-update", "--stdio"], stdin=subprocess.PIPE) as (process, deadline):
        connection = _rpc(process, deadline, 1, "connect", {"supportedTaskKinds": ["agent", "client", "shell"]})
        if connection.get("protocolVersion") not in (3, 4):
            return {}, ["GitHub Copilot CLI does not support the subscription RPC protocol"]
        reply = _rpc(process, deadline, 2, "account.getQuota", {"cachePolicy": "refresh"})
    now = time.time()
    windows = _copilot_windows(reply, now)
    if not windows:
        return {}, ["GitHub Copilot did not report a fresh, finite subscription allowance and reset"]
    return {"copilot": _pool(windows, now)}, []


def _copilot_windows(reply, now):
    details = _object(reply.get("details"))
    if details.get("provider") != "copilot":
        # Older replies only have quotaSnapshots. They can ignore cachePolicy, and
        # their resetDate can be the fetch time (github/copilot-cli#4504).
        return {}
    snapshots = _object(details.get("snapshots"))
    snapshot = _object(snapshots.get("premium_interactions"))
    entitlement = snapshot.get("entitlementRequests")
    if (snapshot.get("isUnlimitedEntitlement") is not False or type(entitlement) not in (int, float)
            or not 0 < entitlement < float("inf")):
        return {}

    unavailable = snapshot.get("hasQuota") is False
    meters = reply.get("meters")
    slots = {}
    if isinstance(meters, list):
        durations = {"PT5H": "five_hour", "P1W": "weekly", "P7D": "weekly", "P1M": "monthly"}
        for meter in meters:
            meter = _object(meter)
            duration = meter.get("windowDuration")
            candidate = durations.get(duration) if isinstance(duration, str) else None
            if meter.get("id") != "premium_interactions" or meter.get("unlimited") is not False or not candidate:
                continue
            if snapshot.get("resetDateEstimated") is True and candidate == "monthly":
                continue
            left = meter.get("percentRemaining")
            if unavailable and left != 0:
                continue
            window = _fresh_window(left, meter.get("resetsAt"), now)
            if window and (candidate not in slots or window["left"] < slots[candidate]["left"]):
                slots[candidate] = window

    # The compatibility map establishes that the modern snapshot is monthly.
    # Its legacy resetDate is deliberately ignored.
    monthly = _object(_object(reply.get("quotaSnapshots")).get("premium_interactions"))
    reset_ms, left = snapshot.get("resetDateEpochMs"), snapshot.get("remainingPercentage")
    if ("monthly" not in slots and monthly and snapshot.get("resetDateEstimated") is not True
            and (not unavailable or left == 0) and type(reset_ms) in (int, float) and 0 < reset_ms < 253402300799000):
        window = _fresh_window(left, reset_ms / 1000, now)
        if window:
            slots["monthly"] = window
    return slots


def _kimi_http(port, token, path, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Kimi Code KAP request timed out")
    # A direct loopback connection avoids proxy and redirect forwarding of the
    # ephemeral bearer. The Kimi process owns its vendor authentication.
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=remaining)
    try:
        connection.request("GET", "/api/v1/" + path, headers={"Authorization": "Bearer " + token})
        response = connection.getresponse()
        if response.status != 200:
            return {}
        body = response.read(MAX_REPLY + 1)
        if len(body) > MAX_REPLY:
            raise ValueError("Kimi Code KAP reply too large")
        reply = _object(json.loads(body))
        return _object(reply.get("data")) if type(reply.get("code")) is int and reply["code"] == 0 else {}
    finally:
        connection.close()


def _kimi_models(config):
    """Bind account quota to the configured managed Kimi model namespace."""
    from .dispatch_inputs import _model_ids

    providers = _object(config.get("providers"))
    provider = _object(providers.get(KIMI_PROVIDER))
    base = provider.get("base_url")
    if (not isinstance(base, str) or base.rstrip("/") not in KIMI_BASE_URLS
            or provider.get("type") != "kimi" or provider.get("has_api_key") is not True
            or provider.get("api_key_env")):
        return []
    managed, other = set(), set()
    for model_id, raw in _object(config.get("models")).items():
        model = _object(raw)
        aliases = model.get("aliases")
        ids = _model_ids([model_id, model.get("model"), model.get("name"), *(aliases if isinstance(aliases, list) else [])])
        provider_id = model.get("providerId") or model.get("provider")
        model_base = model.get("baseUrl")
        if provider_id == KIMI_PROVIDER and (not model_base or model_base == base) and not model.get("has_api_key"):
            managed.update(ids)
        else:
            other.update(alias.casefold() for alias in ids)
    accepted = {alias for alias in managed if alias.casefold() not in other}
    active_provider = config.get("default_provider")
    active_model = config.get("default_model") or provider.get("default_model")
    if active_provider not in (None, KIMI_PROVIDER) or not isinstance(active_model, str) or active_model not in accepted:
        return []
    return sorted(accepted)


def _kimi_windows(reply, now):
    if reply.get("kind") != "ok":
        return {}, False
    usages = _object(_object(reply.get("quota")).get("usages"))
    windows = {}
    # monthCode breaks down monthTotal in the official CLI. A breakdown alone
    # cannot tell whether the combined monthly allowance is exhausted.
    incomplete = "monthCode" in usages and "monthTotal" not in usages
    for name, slot in KIMI_WINDOWS.items():
        if name not in usages:
            continue
        entry = _object(usages[name])
        used = entry.get("usedRatio")
        # Upstream can return zero even when a rolling window is exhausted
        # (MoonshotAI/kimi-code#3908 and #3951).
        valid = type(used) in (int, float) and 0 <= used < float("inf") and (slot == "monthly" or used > 0)
        window = _fresh_window(max(0, 1 - used) * 100, entry.get("resetAt"), now) if valid else None
        if window is None:
            incomplete = True
        else:
            windows[slot] = window
    return windows, incomplete


def _kimi(command):
    if (any(os.environ.get(name) for name in ("KIMI_MODEL_API_KEY", "KIMI_MODEL_BASE_URL", "KIMI_MODEL_PROVIDER_TYPE"))
            or (base := os.environ.get("KIMI_CODE_BASE_URL")) and base.rstrip("/") not in KIMI_BASE_URLS):
        return {}, ["Kimi Code subscription quota does not cover a custom provider"]
    options = {"KIMI_CODE_NO_AUTO_UPDATE": "1", "KIMI_CLI_NO_AUTO_UPDATE": "1", "KIMI_CODE_UPDATE_REEXEC": "1"}
    with _probe([*command, "web", "--host", "127.0.0.1", "--port", "0", "--no-open", "--json"], env=options) as (process, deadline):
        ready = _object(_receive(process.stdout, lambda stream: json.loads(stream.readline(8192)), deadline))
        origin, token = ready.get("origin"), ready.get("token")
        endpoint = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", origin) if isinstance(origin, str) else None
        if (not endpoint or (port := int(endpoint[1])) > 65535 or not isinstance(token, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)):
            return {}, ["Kimi Code did not start an authenticated loopback KAP server"]
        aliases = _kimi_models(_kimi_http(port, token, "config", deadline))
        if not aliases:
            return {}, ["Kimi Code subscription quota is unavailable for the configured model provider"]
        reply = _kimi_http(port, token, "oauth/usage?provider=managed%3Akimi-code", deadline)
    now = time.time()
    windows, incomplete = _kimi_windows(reply, now)
    if not windows:
        return {}, ["Kimi Code did not report a verifiable subscription allowance and reset"]
    errors = ["Kimi Code reported an unverifiable quota window"] if incomplete else []
    return {"kimi": _pool(windows, now, stale=incomplete, models=aliases)}, errors


def read(tool, command):
    readers = {"copilot": _copilot, "kimi": _kimi}
    if tool not in readers:
        return {}, []
    try:
        return readers[tool](command)
    except (OSError, ValueError, subprocess.TimeoutExpired, http.client.HTTPException):
        # Child diagnostics can contain personal context; the fallback is unknown quota.
        return {}, [f"{LABELS[tool]} subscription probe failed"]
