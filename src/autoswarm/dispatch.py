"""Opt-in role selection for a new CLI delegation. No task is started here."""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

from . import dispatch_inputs
from .records import Records, SwarmError, write_json


TOOLS = {"codex": "codex", "agy": "antigravity", "claude": "claude-code"}
ROLE_GUIDE = Path(__file__).parent / "assets" / "references" / "roles.md"


def instructions(role_id="lead"):
    """The lead sees the full guide. A worker sees its own level-two section."""
    guide = ROLE_GUIDE.read_text(encoding="utf-8")
    if role_id == "lead":
        return guide
    # Match the stable ID, never the editable name or summary. An unrecognised
    # custom role keeps its original task brief without borrowing another role.
    for section in re.split(r"(?m)(?=^## )", guide):
        if section.startswith("## ") and section.split(maxsplit=2)[1:2] == [role_id]:
            return section.rstrip()
    return ""


def _check(condition, message):
    if not condition:
        raise SwarmError("invalid_dispatch_config", message)


def _text(value):
    return isinstance(value, str) and value.strip()


def _validate(settings):
    _check(isinstance(settings, dict), "Import role settings with config --import-dispatch PATH")
    roles = settings.get("roles")
    tools = settings.get("tools")
    limits = settings.get("limits", {})
    _check(isinstance(roles, list) and roles and isinstance(tools, dict) and isinstance(limits, dict),
           "Dispatch requires roles, tools and valid limits")
    _check(isinstance(settings.get("ask_first", ""), str), "ask_first must be text")
    for name, tool in tools.items():
        _check(isinstance(tool, dict) and type(tool.get("enabled")) is bool and
               tool.get("billing") in ("plan", "metered") and isinstance(tool.get("models_off", []), list)
               and all(_text(model) for model in tool.get("models_off", [])), f"Invalid tool: {name}")
    for pool, limit in limits.items():
        _check(isinstance(limit, dict) and all(type(n) in (int, float) and 0 <= n <= 100
               for n in (limit.get("stop_5h", 1), limit.get("stop_weekly", 1))), f"Invalid limits: {pool}")
    seen = set()
    for role in roles:
        _check(isinstance(role, dict) and _text(role.get("id")) and role["id"] not in seen,
               "Each role needs a unique id")
        seen.add(role["id"])
        _check(role.get("pick", "order") in ("order", "spare") and role.get("fallback", "ask") in ("lead", "ask")
               and isinstance(role.get("models"), list) and role["models"], f"Invalid role: {role['id']}")
        for item in role["models"]:
            _check(isinstance(item, dict) and _text(item.get("tool")), "Missing candidate tool")
            priority = item.get("priority", 1)
            _check(type(priority) is int and priority > 0, "Priority must be a positive integer")
            _check(all(_text(item[key]) for key in ("model", "family", "effort") if key in item),
                   "Invalid model, family or effort")
            if item["tool"] != "lead":
                _check(item["tool"] in tools and (item.get("model") or item.get("family")),
                       f"Missing tool settings or model in {role['id']}")
    return settings


def import_settings(records: Records, filename):
    # Import once. No dependency on another installation or its runtime state.
    source = _validate(json.loads(Path(filename).expanduser().read_text(encoding="utf-8-sig")))
    tools = {key: {k: value[k] for k in ("enabled", "billing", "models_off") if k in value}
             for key, value in source["tools"].items() if key in TOOLS or key == "gemini"}
    settings = _validate({"roles": source["roles"], "tools": tools, "limits": source.get("limits", {}),
                          "ask_first": source.get("ask_first", "")})
    config = records.config()
    config["dispatch"] = settings
    write_json(records.home / "config.json", config)
    return {"home": str(records.home), "roles": [role["id"] for role in settings["roles"]]}


def _model(item, names):
    if item["tool"] == "claude":
        return item.get("model") or item["family"]
    if "model" in item:
        return item["model"] if item["model"] in names else None
    matches = (name for name in names if item["family"] in name.split("-") and
               (item["tool"] != "agy" or name.endswith("-" + item.get("effort", ""))))
    # Numeric order: version 6.10 follows 6.9.
    return max(matches, key=lambda name: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name)],
               default=None)


def _disabled(tool_settings, model):
    return any(name == model or name in model.split("-") for name in tool_settings.get("models_off", []))


def _pool(tool, model):
    if tool == "agy":
        return "gemini" if model.startswith("gemini") else "3p"
    return tool


def _quota(settings, key, snapshot, now):
    limits = settings.get("limits", {}).get(key, {})
    pool = snapshot.get("pools", {}).get(key, {})
    five, week = pool.get("five_hour"), pool.get("weekly")
    if ((five and five["left"] < limits.get("stop_5h", 1)) or
            (week and week["left"] < limits.get("stop_weekly", 1))):
        return "below_limit", 0
    if pool.get("stale"):
        return "stale", 0
    if not (five or week):
        return "unknown_quota", 0
    spare = math.floor(week["left"] - (week["reset"] - now) * 100 / (7 * 86400)) if week and week.get("reset") else 0
    return "", spare


def _candidate(settings, item, priority, inputs, now):
    tool = item["tool"]
    row = dict(tool=tool, priority=priority, effort=item.get("effort"), reason="", selected=False)
    if tool == "lead":
        return row
    option = settings["tools"][tool]
    row.update(provider=TOOLS.get(tool), model=item.get("model") or item.get("family"))
    if tool not in TOOLS:
        return dict(row, reason="unsupported_tool")
    if not option["enabled"]:
        return dict(row, reason="disabled")
    if option["billing"] != "plan":
        return dict(row, reason="metered")
    snapshot = inputs.get(tool, {})
    model = _model(item, snapshot.get("models", []))
    if not model:
        return dict(row, reason="unavailable" if snapshot.get("error") else "model_unavailable")
    row.update(model=model, pool=_pool(tool, model))
    if tool == "agy":
        row["effort"] = None  # The native ID already includes the effort.
    if _disabled(option, model):
        return dict(row, reason="model_disabled")
    row["reason"], row["weekly_spare"] = _quota(settings, row["pool"], snapshot, now)
    return row


def _choose(settings, role, inputs, now):
    rows = [_candidate(settings, item, item.get("priority", 1 if role.get("pick") == "spare" else index),
                       inputs, now) for index, item in enumerate(role["models"], 1)]
    rows.sort(key=lambda row: row["priority"])
    available = [row for row in rows if not row["reason"]]
    # Keep host slots fixed. Only compare external candidates of equal priority.
    external = iter(sorted((row for row in available if row["tool"] != "lead"),
                           key=lambda row: (row["priority"], -row["weekly_spare"])))
    ranked = [row if row["tool"] == "lead" else next(external) for row in available]
    if ranked:
        ranked[0]["selected"] = True
        decision = "lead" if ranked[0]["tool"] == "lead" else "external"
    else:
        decision = role.get("fallback", "ask")
    return {"id": role["id"], "name": role.get("name", role["id"]),
            "decision": decision, "fallback": not ranked,
            "candidates": ranked + [row for row in rows if row["reason"]]}


def summaries(config):
    """Display text is never consulted when planning or selecting an agent."""
    if "dispatch" not in config:
        return {"roles": []}
    return {"roles": [{"id": role["id"], "name": role.get("name", role["id"]), "what": role.get("what", "")}
                      for role in _validate(config["dispatch"])["roles"]]}


def _find_role(settings, role_id):
    roles = settings["roles"]
    matches = [r for r in roles if r["id"] == role_id] or [r for r in roles if r.get("name") == role_id]
    if len(matches) != 1:
        raise SwarmError("unknown_role", f"Specify a unique role id: {role_id}")
    return matches[0]


def role_guide(config, role_id):
    role = _find_role(_validate(config.get("dispatch")), role_id)
    return {"id": role["id"], "name": role.get("name", role["id"]), "instructions": instructions(role["id"])}


def preview(config, role_id=None):
    if role_id is None and "dispatch" not in config:
        return {"roles": [], "ask_first": ""}
    settings = _validate(config.get("dispatch"))
    roles = settings["roles"] if role_id is None else [_find_role(settings, role_id)]
    tools = {item["tool"] for role in roles for item in role["models"]}
    ready = [key for key, value in settings["tools"].items()
             if key in tools and key in TOOLS and value["enabled"] and value["billing"] == "plan"]
    inputs = dispatch_inputs.read(config, ready) if ready else {}
    now = time.time()
    results = [_choose(settings, role, inputs, now) for role in roles]
    if role_id is not None:
        return results[0]
    return {"instructions": instructions(),
            "ask_first": settings.get("ask_first", ""), "roles": results}


def check_named(config, task, *, allow_metered=False, allow_unknown=False):
    """Apply the same account limits to explicit CLI runs on managed providers."""
    if "dispatch" not in config:
        return
    settings = _validate(config["dispatch"])
    tool = next((k for k, v in TOOLS.items() if v == task["provider"]), None)
    option = settings["tools"].get(tool)
    if not option:
        return
    model = task["native_options"].get("model")
    if not option["enabled"]:
        raise SwarmError("disabled", "This tool is disabled in dispatch settings")
    if not model and (tool == "agy" or option.get("models_off") or allow_metered or allow_unknown):
        raise SwarmError("model_required", "Name the model to check its dispatch settings")
    effort = task["native_options"].get("effort")
    if model and (_disabled(option, model) or (tool == "agy" and effort and _disabled(option, f"{model}-{effort}"))):
        raise SwarmError("model_disabled", "This model is disabled in dispatch settings")
    if option["billing"] != "plan":
        if not allow_metered:
            raise SwarmError("metered", "Get explicit user approval before using --allow-metered with --agent and --model")
        return
    snapshot = dispatch_inputs.read(config, [tool]).get(tool, {})
    reason, _ = _quota(settings, _pool(tool, model), snapshot, time.time())
    if reason == "below_limit" or (reason and not allow_unknown):
        raise SwarmError(reason, "Dispatch stopped by quota policy: " + reason)
