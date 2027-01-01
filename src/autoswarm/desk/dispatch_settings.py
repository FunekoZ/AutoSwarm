"""Edit personal dispatch settings without writing another AutoSwarm home."""
from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict, deque

from .. import dispatch, platform
from ..records import Records, SwarmError, write_json

ROLE_FIELDS = ("id", "name", "what", "pick", "fallback", "coordination")
MODEL_FIELDS = ("tool", "model", "family", "effort", "priority")
TOOL_FIELDS = ("name", "enabled", "billing", "models_off")
LIMIT_FIELDS = ("stop_5h", "stop_weekly")
TOOL_POOLS = {"codex": ("codex",), "agy": ("3p", "gemini"), "claude": ("claude",)}


def _configured(config):
    if "dispatch" not in config:
        raise SwarmError("dispatch_not_configured", "Import dispatch settings before editing them in Desk")
    return dispatch._validate(config["dispatch"])


def _fields(value, keys):
    return {key: value[key] for key in keys if key in value}


def _snapshot(records, saved):
    roles = [dict(_fields(role, ROLE_FIELDS), models=[_fields(model, MODEL_FIELDS) for model in role["models"]])
             for role in saved["roles"]]
    tools = {key: _fields(tool, TOOL_FIELDS) for key, tool in saved["tools"].items()}
    stored_limits = saved.get("limits", {})
    limits = {pool: {key: stored_limits.get(pool, {}).get(key, 1) for key in LIMIT_FIELDS}
              for tool, pools in TOOL_POOLS.items() for pool in pools if tool in tools or pool in stored_limits}
    guides = {role["id"]: dispatch.guide_markdown(role["id"], saved)
              for role in roles if role["id"] in dispatch.BUILTIN_ROLES}
    revision_seed = json.dumps([os.path.normcase(str(records.home)), saved, guides], sort_keys=True, ensure_ascii=False)
    revision = hashlib.sha256(revision_seed.encode("utf-8")).hexdigest()
    return {"revision": revision,
            "settings": {"roles": roles, "tools": tools, "limits": limits, "ask_first": saved.get("ask_first", "")},
            "guides": guides}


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
        for role in submitted), "Each role must retain an existing ID and valid setting fields")
    by_id = {role["id"]: role for role in submitted}
    dispatch._check(len(submitted) == len(by_id) and by_id.keys() == {role["id"] for role in roles},
                    "Desk can edit existing roles only")
    for role in roles:
        update = by_id[role["id"]]
        for key in ("name", "pick"):
            dispatch._check(key not in update or update[key] == role.get(key), f"Role {key} is read-only in Desk")
        role.update(_fields(update, ("what", "fallback", "coordination")))
        if "models" in update:
            role["models"] = _merge_models(role["models"], update["models"])


def _edit_limits(saved, submitted, visible):
    dispatch._check(isinstance(submitted, dict) and submitted.keys() <= visible.keys(),
                    "Invalid dispatch quota pool")
    for pool, values in submitted.items():
        dispatch._check(isinstance(values, dict) and values.keys() <= set(LIMIT_FIELDS),
                        "Only the 5-hour and weekly stop lines can be edited")
        # A boolean must still reach validation when it compares equal to 0 or 1.
        changed = {key: value for key, value in values.items() if value != visible[pool][key] or type(value) is bool}
        if changed:
            saved.setdefault("limits", {}).setdefault(pool, {}).update(changed)


def _edit_guides(roles, submitted, visible):
    dispatch._check(isinstance(submitted, dict) and submitted.keys() <= visible.keys(),
                    "Only existing built-in role guides can be edited")
    for role in roles:
        role_id = role["id"]
        if role_id not in submitted:
            continue
        value = submitted[role_id]
        if value is None or value == dispatch.guide_markdown(role_id):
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
        if "roles" in edited:
            _edit_roles(saved["roles"], edited["roles"])
        _edit_limits(saved, edited.get("limits", {}), visible["limits"])
        _edit_guides(saved["roles"], payload.get("guides", {}), current["guides"])
        if "ask_first" in edited and edited["ask_first"] != visible["ask_first"]:
            saved["ask_first"] = edited["ask_first"]
        after = _snapshot(records, dispatch._validate(saved))
        if after["revision"] != current["revision"]:
            write_json(records.home / "config.json", config)
        return after
