"""Antigravity errors and checkpoint facts shared by ACP transports."""


def quota_error(event, session):
    # ACP does not guarantee a provider-specific reason. Never infer one from
    # message text, a 429, an ordinary RESOURCE_EXHAUSTED or a tool failure.
    error = event["error"]
    data = error.get("data")
    if (type(event["id"]) is not int or "result" in event or error.get("code") not in (-32603, 429)
            or not isinstance(data, dict) or data.get("sessionId", session) != session
            or data.get("category") == "auth" or data.get("willRetry")):
        return False
    reasons = [data["reason"]] if "reason" in data else []
    if isinstance(data.get("details"), list):
        reasons.extend(item.get("reason") for item in data["details"] if isinstance(item, dict)
                       and item.get("@type") == "type.googleapis.com/google.rpc.ErrorInfo")
    return bool(reasons) and all(r in ("QUOTA_EXHAUSTED", "MODEL_QUOTA_EXHAUSTED", "usage_limit_reached")
                                 for r in reasons)


def observe(checkpoint, update):
    kind = update.get("sessionUpdate")
    if kind == "plan":
        checkpoint._plan(update.get("entries"), "content")
        return
    key = update.get("toolCallId")
    if kind not in ("tool_call", "tool_call_update") or not isinstance(key, str) or not key:
        return
    # Updates may carry just a status. Never copy titles, raw input/output or diffs.
    previous = checkpoint.steps.get(key, {})
    action = update.get("kind") or previous.get("action")
    if action not in ("edit", "delete", "move", "execute", "other"):
        return
    status = update.get("status") or previous.get("status")
    locations = update.get("locations")
    paths = (loc.get("path") for loc in locations if isinstance(loc, dict)) if isinstance(locations, list) else ()
    checkpoint._step(key, action, status if status in ("completed", "failed") else "unconfirmed", paths)
