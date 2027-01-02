"""Opt-in role selection for a new CLI delegation. No task is started here."""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

from . import dispatch_inputs, platform
from .providers import DISPATCH_TOOLS as TOOLS, EXTRA_TOOLS, POOL_TO_TOOL, PROVIDER_TO_TOOL
from .records import Records, SwarmError, write_json


WINDOWS = {"five_hour": "stop_5h", "weekly": "stop_weekly", "monthly": "stop_monthly"}


def limit_fields(pool):
    return tuple(WINDOWS.values()) if pool in EXTRA_TOOLS else ("stop_5h", "stop_weekly")


def stop_lines(settings, pool):
    limits = settings.get("limits", {}).get(pool, {})
    return {key: limits.get(key, 1) for key in limit_fields(pool)}


ROLE_DIR = Path(__file__).parent / "assets" / "references" / "roles"
ROLE_ALIASES = {
    "lead": ("主智能体",),
    "planner": ("方案规划", "规划者"),
    "deputy": ("独立评审", "副手"),
    "secretary": ("任务协调", "秘书"),
    "frontend": ("界面与文稿", "前端和文字", "前端文档"),
    "hard": ("复杂问题处理", "难任务"),
    "ordinary": ("常规任务", "普通任务"),
    "mechanical": ("批量处理", "机械活", "机械工作"),
}
BUILTIN_ROLES = {"lead", "ordinary", "frontend", "mechanical"}
ROLE_SELECTION_MARKER = "<!-- role-selection -->"
# Older profiles stored these lines outside the role's editable instructions.
_LEGACY_PARAGRAPHS = {
    "prefer_same_tool": "优先让协调者与执行者使用同一工具，必要时可跨工具协作。",
    "prefer_group_dispatch": "主智能体优先将整组分工交给协调者统一启动，无法成组时可分别派发。",
}


def upgrade_role(role):
    """Fold obsolete preferences into the guide once, without mutating the source."""
    if "coordination" not in role:
        return role
    updated = dict(role)
    prefs = updated.pop("coordination")
    _check(role["id"] == "secretary" and isinstance(prefs, dict)
           and prefs.keys() <= _LEGACY_PARAGRAPHS.keys() and all(type(v) is bool for v in prefs.values()),
           "Invalid legacy role preferences")
    guide = updated.get("guide", "")
    for key, line in _LEGACY_PARAGRAPHS.items():
        if prefs.get(key) and line not in guide:
            guide = guide.rstrip() + "\n\n" + line if guide else line
    if guide:
        updated["guide"] = guide
    return updated


def _enabled_roles(settings):
    return [role for role in settings["roles"] if role.get("enabled", True)]


def _descriptions(settings):
    return [{"id": role["id"], "name": role.get("name", role["id"]), "what": role.get("what", "")}
            for role in _enabled_roles(settings)]


def guide_markdown(role_id, settings=None):
    """Read the configured role's raw Markdown, falling back to its bundled guide."""
    for role in (settings or {}).get("roles", ()):
        if role["id"] == role_id:
            role = upgrade_role(role)
            if "guide" in role:
                return role["guide"]
            break
    if role_id not in BUILTIN_ROLES:
        return ""
    return (ROLE_DIR / f"{role_id}.md").read_text(encoding="utf-8")


def instructions(role_id="lead", settings=None):
    """Render the lead's selection criteria from the same data as roles --summary."""
    guide = guide_markdown(role_id, settings)
    if role_id != "lead":
        return guide
    lines = []
    for role in _descriptions(settings or {"roles": []}):
        label = f"`{role['id']}`"
        if role["name"] != role["id"]:
            label += f" {role['name']}"
        lines.append(f"- {label}  {role['what']}".rstrip())
    rendered = guide.replace(ROLE_SELECTION_MARKER, "\n".join(lines))
    if settings is None:
        return rendered
    lead = next((r for r in settings.get("roles", []) if r["id"] == "lead"), None)
    policy = "当 handoff.continue_in_lead 为 true 时，亲自核对任务简报和断点，完成剩余工作并验收。不要重复派给已耗尽的额度池。"
    if lead:
        mode = lead.get("transfer_mode", "ask")
        if mode == "off":
            policy += "主智能体不转移，继续在当前会话处理。"
        else:
            policy += ("开始长任务、进入下一阶段或接回断额任务时，用 lead-transfer 查看当前额度、停派线和接手候选。"
                       "若剩余额度可能不足以完成下一阶段，才考虑转移。")
            if mode == "ask":
                policy += "每次告知用户进度及拟接手的模型，获本次同意后才可加 --confirmed CHOICE，CHOICE 用预览的 confirmation_choice。候选变化须再确认。"
            else:
                policy += "在既有授权和用户指定的分工内自行决定是否交接。"
            policy += ("交接用 lead-transfer --input FILE，简报写明当前目标、授权、进度、路径、未决事项和验收要求。"
                       "确认启动后停止并行改动，保留原会话收件、审批和交付。无候选按原设置处理。")
    return rendered.rstrip() + "\n\n### 额度与接续\n\n" + policy + "\n"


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
        if "quota_group" in tool:
            _check(name != "agy" and _text(tool["quota_group"]), "Use a shared quota group only on single-pool tools")
    for pool, limit in limits.items():
        _check(isinstance(limit, dict) and all(type(n) in (int, float) and 0 <= n <= 100
               for n in (limit.get(key, 1) for key in limit_fields(pool))), f"Invalid limits: {pool}")
    seen = set()
    for role in roles:
        _check(isinstance(role, dict) and _text(role.get("id")) and role["id"] not in seen,
               "Each role needs a unique id")
        seen.add(role["id"])
        _check(isinstance(role.get("what", ""), str), f"Role {role['id']} needs a text selection criterion")
        enabled = role.get("enabled", True)
        _check(type(enabled) is bool, f"Role {role['id']} enabled must be a boolean")
        _check(role["id"] != "lead" or enabled, "The lead role cannot be disabled")
        if "guide" in role:
            _check(_text(role["guide"]), f"Role {role['id']} needs non-empty Markdown")
            if role["id"] == "lead":
                _check(role["guide"].count(ROLE_SELECTION_MARKER) == 1,
                       "The lead guide must contain exactly one <!-- role-selection --> marker")
        if "transfer_mode" in role:
            _check(role["id"] == "lead" and role["transfer_mode"] in ("auto", "ask", "off"),
                   "Only the lead can set transfer_mode to auto, ask or off")
        if "coordination" in role:
            upgrade_role(role)
        _check(role.get("pick", "order") in ("order", "spare") and role.get("fallback", "ask") in ("lead", "ask")
               and isinstance(role.get("models"), list), f"Invalid role: {role['id']}")
        _check(not enabled or role["models"], f"An enabled role needs a candidate: {role['id']}")
        for item in role["models"]:
            _check(isinstance(item, dict) and _text(item.get("tool")), "Missing candidate tool")
            priority = item.get("priority", 1)
            _check(type(priority) is int and priority > 0, "Priority must be a positive integer")
            _check(all(_text(item[key]) for key in ("model", "family", "effort") if key in item),
                   "Invalid model, family or effort")
            if item["tool"] != "lead":
                _check((item["tool"] in tools or item["tool"] in EXTRA_TOOLS) and (item.get("model") or item.get("family")),
                       f"Missing tool settings or model in {role['id']}")
    return settings


def import_settings(records: Records, filename):
    # Import once. No dependency on another installation or its runtime state.
    source = _validate(json.loads(Path(filename).expanduser().read_text(encoding="utf-8-sig")))
    tools = {key: {k: value[k] for k in ("enabled", "billing", "models_off", "quota_group") if k in value}
             for key, value in source["tools"].items() if key in TOOLS or key == "gemini"}
    settings = _validate({"roles": source["roles"], "tools": tools, "limits": source.get("limits", {}),
                          "ask_first": source.get("ask_first", "")})
    with platform.bookkeeping_lease(records.home / "config.lock"):
        config = records.config()
        # Older model lists may omit guides, enablement and the lead transfer policy.
        previous = {r["id"]: r for r in config.get("dispatch", {}).get("roles", [])}
        for role in settings["roles"]:
            prior = upgrade_role(previous.get(role["id"], {}))
            for key in ("guide", "enabled", "transfer_mode"):
                if key in prior:
                    role.setdefault(key, prior[key])
        settings["roles"] = [upgrade_role(role) for role in settings["roles"]]
        config["dispatch"] = _validate(settings)
        write_json(records.home / "config.json", config)
    return {"home": str(records.home), "roles": [role["id"] for role in settings["roles"]]}


def _model(item, names):
    if item["tool"] == "claude" or (item["tool"] in EXTRA_TOOLS and "model" in item and not names):
        return item.get("model") or item["family"]
    # Match on normalized text, then pass the provider's original ID to its CLI.
    if "model" in item:
        target = item["model"]
        if target in names:
            return target
        return next((name for name in names if name.casefold() == target.casefold()), None)
    fragment = item["family"].casefold()
    suffix = "-" + item.get("effort", "").casefold() if item["tool"] == "agy" else ""
    matches = (name for name in names if fragment in name.casefold() and name.casefold().endswith(suffix))
    # Numeric order: version 6.10 follows 6.9.
    return max(matches, key=lambda name: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name.casefold())],
               default=None)


def _disabled(tool_settings, model):
    folded = model.casefold()
    keys = {folded, *folded.split("-")}
    return any(name.casefold() in keys for name in tool_settings.get("models_off", []))


def _pool(tool, model):
    if tool == "agy":
        return "gemini" if model.casefold().startswith("gemini") else "3p"
    return tool


def related_pools(settings, excluded):
    """Explicitly linked accounts share exclusions, never readings or approval."""
    groups = {pool: settings["tools"].get(tool, {}).get("quota_group") for pool, tool in POOL_TO_TOOL.items()}
    spent = {groups[key] for key in excluded if groups.get(key)}
    return set(excluded) | {key for key, group in groups.items() if group in spent}


def _quota(settings, key, snapshot, now, model=None):
    limits = settings.get("limits", {}).get(key, {})
    pool = snapshot.get("pools", {}).get(key, {})
    week = pool.get("weekly")
    if any(pool.get(window) and (pool[window]["left"] == 0 or pool[window]["left"] < limits.get(field, 1))
           for window, field in WINDOWS.items()):
        return "below_limit", 0
    if dispatch_inputs.stale(pool, now):
        return "stale", 0
    if model is not None and not dispatch_inputs.covers(pool, model):
        return "unknown_quota", 0
    if not any(pool.get(k) for k in WINDOWS):
        return "unknown_quota", 0
    spare = math.floor(week["left"] - (week["reset"] - now) * 100 / (7 * 86400)) if week and week.get("reset") else 0
    return "", spare


def _candidate(settings, item, priority, inputs, now):
    tool = item["tool"]
    row = dict(tool=tool, priority=priority, effort=item.get("effort"), reason="", selected=False)
    if tool == "lead":
        return row
    option = settings["tools"].get(tool)
    row.update(provider=TOOLS.get(tool), model=item.get("model") or item.get("family"))
    if tool not in TOOLS:
        return dict(row, reason="unsupported_tool")
    if not option:
        return dict(row, reason="unconfigured")
    if not option["enabled"]:
        return dict(row, reason="disabled")
    if option["billing"] != "plan":
        return dict(row, reason="metered")
    snapshot = inputs.get(tool, {})
    if snapshot.get("unavailable"):
        return dict(row, reason="unavailable")
    if tool == "jiuwen" and item.get("effort"):
        return dict(row, reason="unsupported_effort")
    model = _model(item, snapshot.get("models", []))
    if not model:
        return dict(row, reason="unavailable" if snapshot.get("error") else "model_unavailable")
    row.update(model=model, pool=_pool(tool, model))
    if tool == "agy":
        row["effort"] = None  # The native ID already includes the effort.
    if _disabled(option, model):
        return dict(row, reason="model_disabled")
    row["reason"], row["weekly_spare"] = _quota(settings, row["pool"], snapshot, now, model)
    return row


def _empty_pool(snapshot, key, now):
    pool = snapshot.get("pools", {}).get(key, {})
    return not dispatch_inputs.stale(pool, now) and any(
        pool.get(window) and pool[window]["left"] == 0 for window in WINDOWS)


def _choose(settings, role, inputs, now, excluded=None, *, excluded_pools=()):
    excluded_pools = related_pools(settings, excluded_pools)
    rows = [_candidate(settings, item, item.get("priority", 1 if role.get("pick") == "spare" else index),
                       inputs, now) for index, item in enumerate(role["models"], 1)]
    rows.sort(key=lambda row: row["priority"])
    for row in rows:
        if excluded and row["tool"] in excluded:
            row["reason"] = excluded[row["tool"]]
        elif row.get("pool") in excluded_pools:
            row["reason"] = "source_pool"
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
        # A stopped worker with only exhausted pools returns the work directly.
        # Missing readings, paid accounts and other blockers keep the configured fallback.
        if excluded_pools and role["id"] != "lead" and all(
            row["reason"] == "source_pool" or (row["reason"] == "below_limit" and
                _empty_pool(inputs.get(row["tool"], {}), row.get("pool"), now)) for row in rows
        ):
            decision = "lead"
    return {**_role_info(role),
            "decision": decision, "fallback": not ranked,
            "candidates": ranked + [row for row in rows if row["reason"]]}


def _role_info(role):
    return {"id": role["id"], "name": role.get("name", role["id"])}


def summaries(config):
    """Expose the same selection criteria without loading any detailed guides."""
    if "dispatch" not in config:
        return {"roles": []}
    return {"roles": _descriptions(_validate(config["dispatch"]))}


def _find_role(settings, role_id, *, exact_id=False):
    roles = settings["roles"]
    matches = [role for role in roles if role["id"] == role_id]
    if not matches and not exact_id:
        matches = ([role for role in roles if role.get("name") == role_id]
                   or [role for role in roles if role_id in ROLE_ALIASES.get(role["id"], ())])
    if len(matches) != 1:
        raise SwarmError("unknown_role", f"Specify a unique role id: {role_id}")
    role = matches[0]
    if not role.get("enabled", True):
        raise SwarmError("role_disabled", f"Role is disabled: {role['id']}")
    return role


def role_guide(config, role_id):
    settings = _validate(config.get("dispatch"))
    role = _find_role(settings, role_id)
    return {**_role_info(role), "instructions": instructions(role["id"], settings)}


def preview(config, role_id=None, *, excluded=None, excluded_pools=(), exact_id=False):
    if role_id is None and "dispatch" not in config:
        return {"roles": [], "ask_first": ""}
    settings = _validate(config.get("dispatch"))
    if role_id is None:
        return {"instructions": instructions("lead", settings), "ask_first": settings.get("ask_first", ""),
                "roles": [{"id": role["id"], "name": role.get("name", role["id"])}
                          for role in _enabled_roles(settings)]}
    role = _find_role(settings, role_id, exact_id=exact_id)
    tools = {item["tool"] for item in role["models"]}
    ready = [key for key, value in settings["tools"].items()
             if key in tools and key in TOOLS and not (excluded and key in excluded)
             and value["enabled"] and value["billing"] == "plan"]
    inputs = dispatch_inputs.for_role(config, ready, role) if ready else {}
    return _choose(settings, role, inputs, time.time(), excluded, excluded_pools=excluded_pools)


def check_named(config, task, *, allow_metered=False, allow_unknown=False):
    """Apply the same account limits to explicit CLI runs on managed providers."""
    if "dispatch" not in config:
        return
    settings = _validate(config["dispatch"])
    tool = PROVIDER_TO_TOOL.get(task["provider"])
    option = settings["tools"].get(tool)
    if not option:
        return
    model = task["native_options"].get("model")
    if not option["enabled"]:
        raise SwarmError("disabled", "This tool is disabled in dispatch settings")
    if not model and (tool in EXTRA_TOOLS or tool == "agy" or option.get("models_off") or allow_metered or allow_unknown):
        raise SwarmError("model_required", "Name the model to check its dispatch settings")
    effort = task["native_options"].get("effort")
    if model and (_disabled(option, model) or (tool == "agy" and effort and _disabled(option, f"{model}-{effort}"))):
        raise SwarmError("model_disabled", "This model is disabled in dispatch settings")
    if option["billing"] != "plan":
        if not allow_metered:
            raise SwarmError("metered", "Get explicit user approval before using --allow-metered with --agent and --model")
        return
    snapshot = dispatch_inputs.for_role(config, [tool], {"models": []}).get(tool, {})
    reason, _ = _quota(settings, _pool(tool, model), snapshot, time.time(), model)
    if not reason and tool in EXTRA_TOOLS and task.get("provider_args"):
        reason = "unknown_quota"  # Per-call native flags can change the account after the probe.
    if reason == "below_limit" or (reason and not allow_unknown):
        raise SwarmError(reason, "Dispatch stopped by quota policy: " + reason)
