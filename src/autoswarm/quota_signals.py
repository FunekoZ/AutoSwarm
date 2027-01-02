"""Recognize terminal, machine-readable quota evidence on native transports."""
import json
import re
from datetime import datetime

from .agy_checkpoint import quota_error as antigravity_quota


def acp_quota_detail(data):
    if any(isinstance(data.get(key), str) and data[key].strip() for key in ("poolId", "meterId")):
        return True
    reset = data.get("resetsAt")
    if isinstance(reset, str) and "T" in reset:
        try:
            iso = reset[:-1] + "+00:00" if reset.endswith("Z") else reset
            return datetime.fromisoformat(iso).tzinfo is not None
        except ValueError:
            pass
    return False


def acp_quota(provider, event, session, advertised):
    error = event.get("error")
    if not isinstance(error, dict) or "result" in event or type(event.get("id")) is not int:
        return False
    code = error.get("code")
    data = error.get("data")
    details = data if isinstance(data, dict) else {}
    if (details.get("sessionId", session) != session or details.get("willRetry")
            or details.get("category") in ("auth", "permission", "cancelled", "rate_limit")
            or any(details.get(key) in (401, 403) for key in ("status", "statusCode", "http_status"))):
        return False

    # The xAI transport flattens a well-known server error code into its terminal
    # error data. The RPC code alone means every HTTP 429 in this CLI.
    if provider == "grok" and code == -32003 and isinstance(data, str):
        return bool(re.match(r"^(?:API error \(status 429(?: [^)]*)?\): )?"
                             r"subscription:free-usage-exhausted(?=[:\s]|$)", data))
    if code == -32003 and (data is None or isinstance(data, dict)):
        # OpenCode's terminal provider.quota mapping has this meaning even
        # without advertising quota snapshots. Other peers may reuse the code.
        return (provider == "opencode" or provider == "jiuwen" and details.get("sessionId") == session
                or advertised or acp_quota_detail(details))
    if provider == "opencode" and code == -32603:
        return details.get("service") == "session" and details.get("errorName") == "provider.quota"
    if provider == "hermes" and code == -32603 and details.get("details") == "admitted_turn_failed":
        # The gateway only raises this descriptor after a failed terminal.
        # Hermes calls its plan card retryable because usage can reset later.
        surface = details.get("error_surface")
        return isinstance(surface, dict) and surface.get("layer") == "billing" and surface.get("code") == "usage_window"
    return provider == "antigravity" and antigravity_quota(event, session)


def opencode_http_quota(error):
    # v1 embeds the final provider error in the assistant info returned to the
    # caller. The same envelope may carry a retryable burst limit or other API error.
    if not isinstance(error, dict) or error.get("name") != "APIError":
        return False
    data = error.get("data")
    if (not isinstance(data, dict) or data.get("isRetryable") is not False
            or data.get("statusCode") not in (None, 402, 429)
            or not isinstance(data.get("responseBody"), str)):
        return False
    try:
        body = json.loads(data["responseBody"])
    except ValueError:
        return False
    detail = body.get("error") if isinstance(body, dict) else None
    if not isinstance(detail, dict):
        return False
    # OpenAI subscription exhaustion and API credit/budget exhaustion. Their
    # message fields are display-only, even when they mention a quota.
    tokens = (detail.get("code"), detail.get("type"))
    return (any(token in ("insufficient_quota", "usage_limit_reached", "billing_hard_limit_reached") for token in tokens)
            or isinstance(detail.get("details"), dict)
            and detail["details"].get("error_code") == "enforced_spend_limit_reached")


def muse_quota(error):
    if not isinstance(error, dict) or error.get("kind") != "modelError" or error.get("retryable") is not False:
        return False
    quota = error.get("quota")
    return (isinstance(quota, dict) and isinstance(quota.get("limitKind"), str) and bool(quota["limitKind"])
            and type(quota.get("resetsAtMs")) is int and quota["resetsAtMs"] > 0)
