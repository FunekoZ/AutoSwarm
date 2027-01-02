"""Muse Session Protocol, using the native host and its durable sessions."""
import json
import time
import uuid

from . import __version__
from .quota_signals import muse_quota
from .records import SwarmError


def command_id():
    # MSP requires a UUIDv7 idempotency key; Python 3.10 has no uuid.uuid7.
    bits = ((time.time_ns() // 1_000_000) << 80) | (uuid.uuid4().int & ((1 << 80) - 1))
    bits = (bits & ~(0xf << 76)) | (7 << 76)
    bits = (bits & ~(3 << 62)) | (2 << 62)
    return str(uuid.UUID(int=bits))


class Muse:
    def __init__(self, native):
        self.n = native
        self.accepting = False
        self.approvals = {}
        self.prompt_command = None
        self.subscription_usage = None

    def start(self):
        self.n.stage("handshake")
        self.n.request("initialize", {"clientInfo": {"name": "autoswarm", "version": __version__}, "capabilities": {"userInputDialogs": True}}, self.initialized)

    def initialized(self, result):
        if result.get("schema", {}).get("version") != 1:
            raise SwarmError("native_protocol_error", "Unsupported Muse MSP schema version")
        self.n.send({"method": "initialized"})
        params = {"commandId": command_id()}
        session = self.n.task.get("native_session_id")
        if session:
            params.update({"sessionId": session, "excludeItems": True})
        else:
            params["workspaceRoot"] = self.n.task["workspace"]
        self.n.stage("session")
        self.n.request("session/resume" if session else "session/start", params, self.started)

    def started(self, result):
        self.n.session(result["session"]["sessionId"])
        self.accepting = True
        options = self.n.task.get("native_options", {})

        def effort(_):
            self.accepted(_)
            if options.get("effort"):
                self.n.request("session/setReasoningEffort", {"commandId": command_id(), "sessionId": self.n.output.session_id, "reasoningEffort": options["effort"]}, self.configured)
            else:
                self.configured({})

        if options.get("model"):
            self.n.request("session/setModel", {"commandId": command_id(), "sessionId": self.n.output.session_id, "model": {"modelId": options["model"]}}, effort)
        else:
            effort({})

    def configured(self, result):
        self.accepted(result)
        self.n.stage("execution")
        self.n.continue_turn(self.n.initial_prompt())

    def accepted(self, result):
        if result.get("status") not in {None, "accepted"}:
            raise SwarmError("native_selection_rejected", "Muse did not accept the requested model/effort: " + str(result))

    def prompt(self, text, images=()):
        """Muse takes text input here; attached images reach it as the paths in the text."""
        self.prompt_command = command_id()
        self.n.request("turn/start", {"commandId": self.prompt_command, "sessionId": self.n.output.session_id,
                                      "input": [{"type": "text", "text": text}]}, self.prompt_accepted)
        return False

    def prompt_accepted(self, result):
        if result.get("commandId", self.prompt_command) == self.prompt_command and result.get("turnId"):
            self.n.turn_id = result["turnId"]

    def checkpoint_item(self, item):
        checkpoint = self.n.checkpoint
        key = item.get("itemId")
        if checkpoint is None or item.get("kind") != "toolCall" or not isinstance(key, str):
            return
        tool = item.get("tool")
        if tool in ("read_file", "glob", "grep", "search"):
            return
        paths = ()
        if tool in ("apply_patch", "edit_file", "write_file", "delete_file", "move_file"):
            action = "edit"
            try:
                args = json.loads(item["args"]) if isinstance(item.get("args"), str) else None
            except ValueError:
                args = None
            if isinstance(args, dict):
                paths = [args.get("path"), args.get("file_path")]
        else:
            action = "execute" if tool in ("bash", "Bash", "shell", "run_command") else "other"
        status = item.get("status")
        checkpoint._step(key, action, status if status in ("completed", "failed", "cancelled", "rejected") else "unconfirmed", paths)

    def quota_conflicts_with_usage(self, quota):
        # Some hosts send a tierLimit stop for a window they still report as
        # available. Compare only a fresh complete observation from this host
        # and only when the stop's reset identifies one of those windows.
        usage = self.subscription_usage or {}
        observed = usage.get("observedAtMs")
        now = time.time_ns() // 1_000_000
        if type(observed) is not int or not 0 <= now - observed <= 600_000 or quota["limitKind"] != "tierLimit":
            return False
        windows = (usage.get("window"), usage.get("weekly"))
        return (all(isinstance(row, dict) and type(row.get("usedPercent")) is int and 0 <= row["usedPercent"] < 100
                    and type(row.get("resetsAtMs")) is int and row["resetsAtMs"] > now for row in windows)
                and any(row["resetsAtMs"] == quota["resetsAtMs"] for row in windows))

    def approval(self, params):
        native_id = params["approvalId"]
        requirement = params["currentRequirementId"]
        key = native_id + ":" + json.dumps(requirement, sort_keys=True)
        previous = self.approvals.get(native_id)
        if previous and previous != key:
            self.n.broker.withdraw(previous, "native_requirement_updated")
        self.approvals[native_id] = key
        choices = params.get("availableChoices", [])
        scopes = ["once"] + (["session"] if any(item.get("decision") == "approvedForSession" and item.get("scope") == "session" for item in choices) else [])

        def reply(value):
            decision = "approvedForSession" if value["scope"] == "session" else "approved"
            if value["decision"] == "deny":
                # Native safety reviews can offer abort rather than denied.
                decision = "denied" if any(item.get("decision") == "denied" for item in choices) else "abort"
            choice = next((item for item in choices if item.get("decision") == decision and (value["decision"] == "deny" or item.get("scope") == value["scope"])), None)
            if not choice:
                raise SwarmError("unsupported_approval_scope", "Muse did not offer this approval decision")
            body = {"sessionId": self.n.output.session_id, "commandId": command_id(), "approvalId": native_id, "requirementId": requirement, "choiceId": choice["choiceId"]}
            if value.get("message") and choice.get("acceptsFeedback"):
                body["feedback"] = value["message"]
            result = self.n.command("approval/decide", body)
            if result.get("status") not in {None, "accepted"}:
                raise SwarmError("native_answer_rejected", "Muse did not admit this decision: " + str(result))

        self.n.broker.request(key, self.n.output.session_id, params, reply, scopes=scopes)

    def user_input(self, params):
        native_id = "userInput:" + params["userInputId"]
        def answer(value):
            body = value["response"]
            action = body.get("action", "answer")
            command = {"commandId": command_id(), "sessionId": self.n.output.session_id, "userInputId": params["userInputId"]}
            if action == "answer":
                command["answers"] = body["answers"]
            elif action == "clarify":
                command["clarification"] = body["clarification"]
            elif body.get("reason"):
                command["reason"] = body["reason"]
            result = self.n.command("userInput/" + action, command)
            if result.get("status") != "accepted":
                raise SwarmError("native_answer_rejected", "Muse did not admit this input: " + str(result))
        self.n.broker.request(native_id, self.n.output.session_id, params, answer, interaction="muse-question",
                              on_receive=lambda: self.n.send({"method": "userInput/engaged", "params": {"sessionId": self.n.output.session_id, "userInputId": params["userInputId"]}}))

    def feed(self, event):
        method, params = event.get("method"), event.get("params", {})
        if method == "usage/changed" and "id" not in event and isinstance(params, dict):
            if type(params.get("observedAtMs")) is int and (self.subscription_usage is None
                    or params["observedAtMs"] >= self.subscription_usage["observedAtMs"]):
                self.subscription_usage = params
            return
        if params.get("sessionId") != self.n.output.session_id or not self.accepting:
            if "id" in event:
                self.n.unknown(event)
            return
        if method == "turn/started":
            if self.prompt_command and params.get("commandId") == self.prompt_command:
                self.n.turn_id = params.get("turnId")
        elif method in {"item/started", "item/updated", "item/completed"}:
            item = params.get("item", {})
            turn = item.get("turnId")
            if self.prompt_command and not self.n.turn_done.is_set() and turn in (None, self.n.turn_id):
                if turn and turn == self.n.turn_id:
                    self.checkpoint_item(item)
                if method == "item/completed" and item.get("kind") == "agentMessage":
                    self.n.output.content = item.get("text", "")
        elif method == "session/todoListChanged":
            if self.n.checkpoint is not None and self.prompt_command and self.n.turn_id and not self.n.turn_done.is_set():
                self.n.checkpoint._plan(params.get("items"), "text")
        elif method == "turn/completed":
            turn = params.get("turnId")
            if not self.prompt_command or self.n.turn_done.is_set() or turn not in (None, self.n.turn_id):
                return
            terminal, error = params.get("terminal"), params.get("error")
            quota = bool(turn and terminal == "failed" and self.n.quota_eligible() and muse_quota(error)
                         and not self.quota_conflicts_with_usage(error["quota"]))
            self.prompt_command = None
            self.n.output.terminal = quota or terminal == "completed"
            self.n.output.cancelled = terminal == "cancelled"
            self.n.output.error = str(error) if error else None
            self.n.output.finish_reason = terminal
            if quota:
                self.n.output.error_code = "quota_exhausted"
            self.n.finish_turn()
        elif method in {"userInput/request", "userInput/requested"}:
            # This is a presentation receipt, not an answer. Duplicate replay
            # after subscribe shares one durable userInputId record.
            self.user_input(params)
            if "id" in event:
                self.n.send({"id": event["id"], "result": {}})
        elif method == "userInput/settled":
            self.n.broker.withdraw("userInput:" + str(params.get("userInputId")), "resolved_by_native")
        elif method in {"approval/request", "approval/requested", "approval/updated"}:
            if "id" in event:
                self.n.send({"id": event["id"], "result": {}})
            self.approval(params)
        elif method == "approval/resolved":
            previous = self.approvals.get(params.get("approvalId"))
            if previous:
                self.n.broker.withdraw(previous, "resolved_by_native")
        elif "id" in event or (isinstance(method, str) and method.startswith(("userInput/", "approval/"))):
            self.n.unknown(event)
