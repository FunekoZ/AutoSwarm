"""Edit personal dispatch settings without writing another AutoSwarm home."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import defaultdict, deque
from pathlib import Path

from .. import dispatch, platform
from ..providers import EXTRA_TOOLS, TOOL_POOLS
from ..records import Records, SwarmError, write_json

ROLE_FIELDS = ("id", "name", "what", "pick", "fallback", "enabled", "transfer_mode")
MODEL_FIELDS = ("tool", "model", "family", "effort", "priority")
TOOL_FIELDS = ("name", "enabled", "billing", "models_off")
DEFAULTS_PATH = Path(__file__).resolve().parents[1] / "assets" / "dispatch-defaults.json"
CUSTOM_ID = re.compile(r"custom_[0-9a-f]{32}")


def _configured(config):
    if "dispatch" not in config:
        raise SwarmError("dispatch_not_configured", "Import dispatch settings before editing them in Desk")
    return dispatch._validate(config["dispatch"])


def _fields(value, keys):
    return {key: value[key] for key in keys if key in value}


def _defaults(tools):
    bundled = json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))
    roles = bundled["roles"]
    for role in roles:
        role["enabled"] = True
        role.setdefault("pick", "order")
        if role["id"] == "lead":
            role["transfer_mode"] = "ask"
        role["models"] = [row for row in role["models"] if row["tool"] == "lead" or row["tool"] in tools] or [
            {"tool": "lead", "priority": 1},
        ]
    return {"roles": roles, "guides": {role["id"]: dispatch.guide_markdown(role["id"]) for role in roles},
            "ask_first": bundled["ask_first"]}


def _snapshot(records, saved):
    roles = [dict(_fields(role, ROLE_FIELDS), name=role.get("name") or role["id"], enabled=role.get("enabled", True),
                  models=[_fields(model, MODEL_FIELDS) for model in role["models"]])
             for role in saved["roles"]]
    tools = {key: _fields(tool, TOOL_FIELDS) for key, tool in saved["tools"].items()}
    # Presentation only. Saving a role or a stop line must not enroll the CLI
    # in check_named and thereby disable an existing unmanaged manual command.
    for key in EXTRA_TOOLS:
        tools.setdefault(key, {"enabled": False, "billing": "metered", "managed": False})
    stored_limits = saved.get("limits", {})
    limits = {pool: dispatch.stop_lines(saved, pool)
              for tool, pools in TOOL_POOLS.items() for pool in pools if tool in tools or pool in stored_limits}
    defaults = _defaults(saved["tools"])
    guides = {role["id"]: dispatch.upgrade_role(role).get("guide", defaults["guides"].get(role["id"], ""))
              for role in saved["roles"]}
    revision_seed = json.dumps([os.path.normcase(str(records.home)), saved, guides, defaults],
                               sort_keys=True, ensure_ascii=False)
    revision = hashlib.sha256(revision_seed.encode("utf-8")).hexdigest()
    return {"revision": revision,
            "settings": {"roles": roles, "tools": tools, "limits": limits, "ask_first": saved.get("ask_first", "")},
            "guides": guides, "defaults": defaults}


def load(records: Records) -> dict:
    """Read editable settings and unrendered role Markdown from this record home."""
    return _snapshot(records, _configured(records.config()))


def _merge_models(previous, submitted):
    dispatch._check(isinstance(submitted, list) and all(
        isinstance(row, dict) and row.keys() <= set(MODEL_FIELDS)
        and all(isinstance(value, (str, int)) for value in row.values()) for row in submitted),
        "Each candidate must contain only tool, model or family, effort and priority")
    # Carry hidden fields with a retained candidate, even when it moves or changes effort.
    full_ids, selection_ids = defaultdict(deque), defaultdict(deque)
    for index, row in enumerate(previous):
        selection = (row.get("tool"), row.get("model"), row.get("family"))
        full_ids[(*selection, row.get("effort"))].append(index)
        selection_ids[selection].append(index)
    matches, used = [None] * len(submitted), set()
    for source, keys in ((full_ids, MODEL_FIELDS[:4]), (selection_ids, MODEL_FIELDS[:3])):
        for index, row in enumerate(submitted):
            if matches[index] is not None:
                continue
            candidates = source.get(tuple(row.get(key) for key in keys))
            while candidates and candidates[0] in used:
                candidates.popleft()
            if candidates:
                match = candidates.popleft()
                matches[index] = match
                used.add(match)
    merged = []
    for row, match in zip(submitted, matches):
        hidden = {key: value for key, value in previous[match].items() if key not in MODEL_FIELDS} if match is not None else {}
        merged.append({**hidden, **row})
    return merged


def _edit_roles(roles, submitted):
    dispatch._check(isinstance(submitted, list) and all(
        isinstance(role, dict) and isinstance(role.get("id"), str) and role.keys() <= set(ROLE_FIELDS) | {"models"}
        for role in submitted), "Each role must contain an ID and valid setting fields")
    previous = {role["id"]: role for role in roles}
    ids = {role["id"] for role in submitted}
    dispatch._check(len(submitted) == len(ids), "Each role needs a unique ID")
    dispatch._check("lead" not in previous or "lead" in ids, "The lead role cannot be deleted")

    edited, names = [], set()
    for update in submitted:
        role_id = update["id"]
        exists = role_id in previous
        dispatch._check(exists or role_id in dispatch.BUILTIN_ROLES or CUSTOM_ID.fullmatch(role_id),
                        "New custom roles need a custom_ ID followed by 32 UUID hex digits")
        role = dict(previous.get(role_id, {"id": role_id}))
        previous_name = role.get("name") or role_id
        name = update.get("name", previous_name if exists else None)
        dispatch._check(dispatch._text(name), "Role names cannot be empty")
        name = name.strip()
        dispatch._check(name.casefold() not in names, "Role names must be unique")
        names.add(name.casefold())
        if not exists or name != previous_name:
            role["name"] = name

        enabled = update.get("enabled", role.get("enabled", True))
        dispatch._check(type(enabled) is bool, "Role enabled must be a boolean")
        dispatch._check(role_id != "lead" or enabled, "The lead role cannot be disabled")
        if enabled != role.get("enabled", True):
            role["enabled"] = enabled
        role.update(_fields(update, ("what", "pick", "fallback")))
        if role_id == "lead" and update.get("transfer_mode") == "ask":
            role.pop("transfer_mode", None)
        elif "transfer_mode" in update:
            role["transfer_mode"] = update["transfer_mode"]
        if "models" in update:
            role["models"] = _merge_models(role.get("models", []), update["models"])
        edited.append(role)
    return edited


def _edit_limits(saved, submitted, visible):
    dispatch._check(isinstance(submitted, dict) and submitted.keys() <= visible.keys(),
                    "Invalid dispatch quota pool")
    for pool, values in submitted.items():
        dispatch._check(isinstance(values, dict) and values.keys() <= visible[pool].keys(),
                        "Only the displayed stop lines can be edited")
        # A boolean must still reach validation when it compares equal to 0 or 1.
        changed = {key: value for key, value in values.items() if value != visible[pool][key] or type(value) is bool}
        if changed:
            saved.setdefault("limits", {}).setdefault(pool, {}).update(changed)


def _edit_guides(roles, submitted, previous_ids, defaults):
    ids = previous_ids | {role["id"] for role in roles}
    dispatch._check(isinstance(submitted, dict) and submitted.keys() <= ids,
                    "Only configured role guides can be edited")
    for role in roles:
        role_id = role["id"]
        if role_id not in submitted:
            continue
        value = submitted[role_id]
        dispatch._check(value is None or isinstance(value, str), "Role guides must be Markdown text")
        if value is None or value == defaults.get(role_id) or (role_id not in defaults and not value.strip()):
            role.pop("guide", None)
        else:
            role["guide"] = value


def save(records: Records, payload: dict) -> dict:
    """Save only the editable fields, requiring the revision loaded by the editor."""
    dispatch._check(isinstance(payload, dict) and isinstance(payload.get("revision"), str) and
                    isinstance(payload.get("settings"), dict), "Supply settings and the loaded revision")
    edited = payload["settings"]
    dispatch._check(edited.keys() <= {"roles", "tools", "limits", "ask_first"}, "Invalid dispatch settings fields")
    with platform.bookkeeping_lease(records.home / "config.lock"):
        config = records.config()
        saved = _configured(config)
        current = _snapshot(records, saved)
        if current["revision"] != payload["revision"]:
            raise SwarmError("dispatch_settings_conflict", "Dispatch settings changed. Reload them before saving.")
        visible = current["settings"]
        dispatch._check(edited.get("tools", visible["tools"]) == visible["tools"], "Tool settings are read-only in Desk")
        guides = payload.get("guides", {})
        if "roles" in edited or guides:
            saved["roles"] = [dispatch.upgrade_role(role) for role in saved["roles"]]
        if "roles" in edited:
            saved["roles"] = _edit_roles(saved["roles"], edited["roles"])
        _edit_limits(saved, edited.get("limits", {}), visible["limits"])
        _edit_guides(saved["roles"], guides, set(current["guides"]), current["defaults"]["guides"])
        if "ask_first" in edited and edited["ask_first"] != visible["ask_first"]:
            saved["ask_first"] = edited["ask_first"]
        after = _snapshot(records, dispatch._validate(saved))
        if after["revision"] != current["revision"]:
            write_json(records.home / "config.json", config)
        return after
