"""Owned native transports. No SDK dependency or shared orchestration service."""
from __future__ import annotations

import json
import errno
import threading
import urllib.parse
import urllib.request
import urllib.error
import uuid
from collections import deque
from dataclasses import dataclass, field

from . import __version__
from .approvals import Broker
from .quota_signals import opencode_http_quota
from .records import SwarmError

# Claude Code reads input written during a turn at its next tool boundary; with
# none left it runs that input as a follow-up turn right after the result.
CLAUDE_FOLLOWUP_GRACE = 3.0
from .providers import ACP_PROVIDERS, ANTIGRAVITY_LOGIN

OPENCODE_EDIT_TOOLS = {"edit", "write", "apply_patch", "multiedit"}
OPENCODE_READ_TOOLS = {"read", "glob", "grep", "list", "webfetch", "websearch", "todoread"}


def opencode_step(part):
    state, tool, key = part.get("state"), part.get("tool"), part.get("id")
    if part.get("type") != "tool" or not isinstance(state, dict) or not isinstance(key, str) or not isinstance(tool, str):
        return None
    if tool in OPENCODE_READ_TOOLS:
        return None
    status = {"completed": "completed", "error": "failed"}.get(state.get("status"), "unconfirmed")
    action = "edit" if tool in OPENCODE_EDIT_TOOLS else "execute" if tool == "bash" else "other"
    args = state.get("input")
    path = args.get("filePath") if tool in OPENCODE_EDIT_TOOLS and isinstance(args, dict) else None
    return key, action, status, [path]


@dataclass
class Output:
    session_id: str | None = None
    content: str = ""
    error: str | None = None
    error_code: str | None = None
    terminal: bool = False
    permission_denials: list = field(default_factory=list)
    finish_reason: str | None = None
    cancelled: bool = False


class Native:
    def __init__(self, records, task, process, output, session_changed, progress=lambda phase, **details: None):
        self.task, self.process, self.output = task, process, output
        self.session_changed = session_changed
        self.progress = progress
        self.checkpoint = None
        self.phase = "startup"
        self.broker = Broker(records, task)
        self.write_lock = threading.Lock()
        self.request_lock = threading.Lock()
        self.sequence = 0
        self.callbacks = {}
        self.rpc_errors = {}
        self.turn_done = threading.Event()
        self.turn_id = None
        self.turn_interrupting = False
        self.claude_prompt_uuid = None
        self.ready = False
        self.control_errors = {}
        self.claude_lock = threading.Lock()
        self.claude_inserted = False
        self.claude_followup = None
        self.claude_assignment_done = False
        self.claude_window_rejected = False
        self.claude_credits_rejected = False
        self.pending_quota_error = None
        self.endpoint = task.get("native_endpoint")
        self.opencode_progress = None
        self.opencode_lock = threading.Lock()
        self.stream = None
        self.work = None
        self.finished = threading.Event()
        self.adapter = None
        self.initial_messages = []
        if task["provider"] in ACP_PROVIDERS or task.get("native_transport") == "acp":
            from .acp import ACP
            self.adapter = ACP(self)
        elif task["provider"] == "muse":
            from .muse import Muse
            self.adapter = Muse(self)

    def session(self, session_id):
        if session_id != self.output.session_id:
            self.claude_window_rejected = False
            self.claude_credits_rejected = False
            self.pending_quota_error = None
            self.output.session_id = session_id
            self.session_changed(session_id)

    def send(self, value):
        if self.adapter:
            value = {"jsonrpc": "2.0", **value}
        with self.write_lock:
            self.broker.check_reply()
            self.process.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
            self.process.stdin.flush()

    def end_input(self):
        with self.write_lock:
            if not self.process.stdin.closed:
                try:
                    self.process.stdin.close()
                except OSError as error:
                    # Windows may use EINVAL rather than EPIPE after a peer
                    # exits. Closing its pipe must not hide the final receipt.
                    if not isinstance(error, BrokenPipeError) and self.process.poll() is None:
                        raise

    def request(self, method, params, callback, on_error=None):
        with self.request_lock:
            self.sequence += 1
            request_id = self.sequence
            self.callbacks[request_id] = callback
            if method == "session/prompt" and self.adapter:
                # Register before send: the reader can see a reply before request() returns.
                self.adapter.active_prompt = (request_id, params["sessionId"])
            if on_error:
                self.rpc_errors[request_id] = on_error
        self.send({"id": request_id, "method": method, "params": params})
        return request_id

    def command(self, method, params):
        """Await a native ACK on a broker worker, leaving its reader free."""
        done = threading.Event()
        result = {}
        def accepted(value):
            result["value"] = value
            done.set()
        def rejected(error):
            result["error"] = error
            done.set()
        self.request(method, params, accepted, rejected)
        while not done.wait(0.1):
            if self.broker.closed.is_set() or self.turn_done.is_set():
                # Keep callbacks until a late ACK arrives; it belongs only to
                # this command and cannot answer a later native request.
                raise SwarmError("native_reply_interrupted", "Native turn/connection ended before the response was acknowledged; inspect the retained attempt")
        if "error" in result:
            raise SwarmError("native_answer_rejected", json.dumps(result["error"], ensure_ascii=False))
        return result.get("value", {})

    def unknown(self, event, *, control=False, error=None):
        self.broker.unsupported(event.get("request_id", event.get("id")), {**event, **({"bridge_error": str(error)} if error else {})})
        if control:
            self.send({"type": "control_response", "response": {"subtype": "error", "request_id": event["request_id"], "error": "Unsupported native interaction; the parent has the original request and diagnostics"}})
        elif "id" in event:
            self.send({"id": event["id"], "error": {"code": -32601, "message": "Unsupported native interaction; reported to the assigning parent: " + str(event.get("method"))}})

    def rpc_response(self, event):
        callback = self.callbacks.pop(event["id"])
        failure = self.rpc_errors.pop(event["id"], None)
        if "error" in event:
            error = event["error"]
            if failure:
                failure(error)
                return
            if "already has an active writer" in str(error.get("message", "")):
                # Codex lets one process write a thread: the Codex app, an editor extension or a Codex
                # left from an earlier turn has it open. Waiting does not help; closing it there does.
                raise SwarmError("native_session_busy", "This conversation is open in another Codex process (the Codex app, an "
                                 "editor extension, or a Codex still running from an earlier turn). Close it there, then send "
                                 "the message again. Codex: " + json.dumps(error, ensure_ascii=False))
            data = error.get("data")
            code = ("native_auth_required" if error.get("code") == -32000 and (
                "auth" in str(error.get("message", "")).lower()
                or isinstance(data, dict) and data.get("category") == "auth") else "native_rpc_error")
            if code == "native_auth_required" and self.task["provider"] == "antigravity":
                raise SwarmError(code, ANTIGRAVITY_LOGIN)
            if self.adapter and self.task["provider"] != "muse" and self.adapter.quota_stop(event):
                return
            raise SwarmError(code, json.dumps(error, ensure_ascii=False))
        callback(event.get("result", {}))

    def initial_prompt(self):
        from .messages import context, envelope, pending, receipt
        text = self.task["prompt"]
        skill = self.task.get("skill")
        role = self.task.get("role")
        if not role and (skill or {}).get("name") == "autoswarm":
            role = "lead"
        first = not self.task.get("previous_call") and not self.task.get("message_only")
        settings = self.broker.records.config().get("dispatch") if role and first else None
        guide = ""
        if settings:
            from .dispatch import instructions
            guide = instructions(role, settings)
        if (self.task.get("communication") or guide) and not self.task.get("message_only"):
            text += context(self.task)
        if guide and role == "lead":
            text += ("\n\n[AutoSwarm lead]\n" + guide +
                     "\nask_first\n" + settings.get("ask_first", "") + "\n[/AutoSwarm lead]")
        elif guide:
            text += ("\n\n[AutoSwarm worker]\n你是下列角色的执行者。只执行委托范围内属于自己的职责。"
                     "由主智能体负责的选择、授权和验收仍交给主智能体。\n" + guide + "\n[/AutoSwarm worker]")
        # A mentioned Skill is loaded the native way, as if the user had typed the mention:
        # Codex takes a skill input item, agents that list skills among their commands run it
        # as one (skills.MENTIONS); the others are told where the Skill is.
        if skill and self.task["provider"] == "codex":
            self.mention = {"type": "skill", "name": skill["name"], "path": skill["path"]}
        elif skill:
            from .skills import MENTIONS
            command = MENTIONS.get(self.task["provider"])
            if command and skill["name"] == "autoswarm":
                text = command + " " + text
            else:
                text = f"Use your {skill['name']} skill for this task; its instructions are in {skill['path']}.\n\n" + text
        from .attachments import note
        if self.task.get("message_only"):
            values = pending(self.broker.records, self.task["agent_id"])
            self.initial_messages = values
            text += envelope(self.task, values)
            self.next_attachments = [item for value in values for item in value.get("attachments", [])]
            for value in values:
                receipt(self.broker.records, value, "submitted", mechanism="native_resume", call_id=self.task["call_id"])
        else:
            text += note(self.task.get("attachments"))
            self.next_attachments = self.task.get("attachments", [])
        return text

    def reset_output(self):
        self.claude_window_rejected = False
        self.claude_credits_rejected = False
        self.pending_quota_error = None
        for key, value in vars(Output(session_id=self.output.session_id)).items():
            setattr(self.output, key, value)

    def quota_eligible(self):
        # An unfinished approval or cancellation must remain with the owning
        # session, even if a peer reports a quota-shaped error at the same time.
        return (self.ready and not self.task.get("message_only") and not self.turn_interrupting
                and not self.output.cancelled and not self.turn_done.is_set()
                and not (self.broker.directory / "cancel.json").exists()
                and not any((path / "request.json").exists() and not (path / "resolution.json").exists()
                            for path in self.broker.native_requests.copy().values()))

    def continue_turn(self, text, attachments=None):
        """Start a turn; its images go to the agent natively where it accepts them (the text names every attachment)."""
        from .attachments import data, images as pictures
        if attachments is None:
            attachments, self.next_attachments = getattr(self, "next_attachments", []), []
        images = pictures(attachments)
        self.broker.new_turn()
        self.reset_output()
        self.claude_assignment_done = False
        self.turn_done.clear()
        self.turn_id = None
        self.turn_interrupting = False
        self.ready = True
        with self.claude_lock:
            self.claude_inserted = False
        # A resumed session keeps its ID, so session_changed need not fire.
        self.stage("execution")
        if self.adapter:
            if not self.adapter.prompt(text, images) and images:
                # It does not take images: it has their paths in the text, like any other file.
                self.progress(self.phase, images_as_paths=True)
        elif self.task["provider"] == "codex":
            options = self.task.get("native_options", {})
            mention, self.mention = getattr(self, "mention", None), None
            # Codex reads a local image itself (as its -i option does) and keeps it in the session.
            local_images = [{"type": "localImage", "path": item["path"]} for item in images]
            self.request("turn/start", {"threadId": self.output.session_id, "input": [{"type": "text", "text": text}, *local_images, *([mention] if mention else [])], **{key: options[key] for key in ("model", "effort") if key in options}},
                         lambda value: self.codex_turn_started(value.get("turn", {}).get("id")))
        elif self.task["provider"] == "claude-code":
            content = [{"type": "text", "text": text}, *({"type": "image", "source": {"type": "base64", "media_type": item["mime"], "data": data(item)}} for item in images)] if images else text
            self.claude_prompt_uuid = str(uuid.uuid4())
            self.send({"type": "user", "uuid": self.claude_prompt_uuid, "session_id": self.output.session_id or "", "message": {"role": "user", "content": content}, "parent_tool_use_id": None})
        else:
            self.work = threading.Thread(target=self.opencode_prompt, args=(text, images), daemon=True)
            self.work.start()

    def insert(self, text, accepted, rejected):
        name = self.task["provider"]
        if name == "codex" and self.turn_id:
            self.request("turn/steer", {"threadId": self.output.session_id, "expectedTurnId": self.turn_id, "input": [{"type": "text", "text": text}]}, accepted, rejected)
            return True
        if name == "muse" and self.turn_id:
            from .muse import command_id
            self.request("turn/steer", {"commandId": command_id(), "sessionId": self.output.session_id, "expectedTurnId": self.turn_id, "input": [{"type": "text", "text": text}]}, accepted, rejected)
            return True
        if name == "opencode":
            def submit():
                try:
                    accepted(self.http("POST", "/session/" + urllib.parse.quote(self.output.session_id, safe="") + "/message", {"noReply": True, "parts": [{"type": "text", "text": text}]}))
                except Exception as error:
                    rejected(error)
            threading.Thread(target=submit, daemon=True).start()
            return True
        if name == "claude-code" and self.output.session_id and not self.turn_done.is_set():
            # stream-json input written mid-turn is queued by Claude itself: taken at
            # the next tool boundary, or run as a follow-up turn (see claude()).
            with self.claude_lock:
                self.claude_inserted = True
            self.send({"type": "user", "session_id": self.output.session_id, "message": {"role": "user", "content": text}, "parent_tool_use_id": None})
            accepted({"queued": True})
            return True
        # ACP v1 has no live input; its mail is delivered at a turn boundary
        # (or after an interrupt, for urgent mail).
        return False

    def interrupt(self, rejected):
        self.turn_interrupting = True
        name = self.task["provider"]
        if name == "codex" and self.turn_id:
            self.request("turn/interrupt", {"threadId": self.output.session_id, "turnId": self.turn_id}, lambda _: None, rejected)
        elif name == "muse":
            from .muse import command_id
            params = {"sessionId": self.output.session_id, "commandId": command_id()}
            if self.turn_id:
                params["turnId"] = self.turn_id
            self.request("turn/interrupt", params, lambda _: None, rejected)
        elif self.adapter:
            self.adapter.interrupt()
        elif name == "claude-code":
            key = "autoswarm_interrupt_" + str(self.sequence)
            self.sequence += 1
            self.control_errors[key] = rejected
            self.send({"type": "control_request", "request_id": key, "request": {"subtype": "interrupt"}})
        elif name == "opencode":
            def stop():
                try:
                    self.http("POST", "/session/" + urllib.parse.quote(self.output.session_id, safe="") + "/abort", {})
                except Exception as error:
                    rejected(error)
            threading.Thread(target=stop, daemon=True).start()
        else:
            rejected("This native transport did not expose a running turn to interrupt")

    def claude_settle(self):
        with self.claude_lock:
            if self.claude_followup is None:
                return
            self.claude_followup = None
        self.finish_turn()

    def finish_turn(self):
        # A completed/cancelled native turn cannot accept a late permission
        # answer. Keep its record, and let the next turn ask afresh if needed.
        for path in (self.broker.directory / "approvals").glob("approval_*"):
            from .records import read_json
            request = read_json(path / "request.json")
            if request:
                self.broker.withdraw(request["native_request_id"], "cancelled" if (self.broker.directory / "cancel.json").exists() else "native_turn_ended", epoch=request.get("native_turn", self.broker.epoch))
        self.turn_done.set()

    def start(self):
        if self.adapter:
            self.adapter.start()
        elif self.task["provider"] == "codex":
            def initialized(_):
                self.send({"method": "initialized", "params": {}})
                options = {"cwd": self.task["workspace"], **{key: value for key, value in self.task.get("native_options", {}).items() if key != "effort"}}
                if self.task.get("native_session_id"):
                    options["threadId"] = self.task["native_session_id"]
                self.request("thread/resume" if self.task.get("native_session_id") else "thread/start", options, started)

            def started(value):
                self.session(value["thread"]["id"])
                self.continue_turn(self.initial_prompt())

            self.request("initialize", {"clientInfo": {"name": "autoswarm-child", "version": __version__}}, initialized)
        elif self.task["provider"] == "claude-code":
            self.send({"type": "control_request", "request_id": "autoswarm_initialize", "request": {"subtype": "initialize"}})
        else:
            self.work = threading.Thread(target=self.opencode, daemon=True)
            self.work.start()

    def feed(self, line):
        if self.task["provider"] == "opencode" and not self.adapter:
            return
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        if self.checkpoint is not None and not self.adapter and self.ready and not self.turn_done.is_set():
            self.checkpoint.observe(event, self.output.session_id, self.turn_id)
        if event.get("method") or event.get("type") == "control_request":
            try:
                self.dispatch(event)
            except (SwarmError, KeyError, TypeError, AttributeError) as error:
                self.unknown(event, control=event.get("type") == "control_request", error=error)
        else:
            self.dispatch(event)

    def eof(self):
        # A final event takes precedence over preliminary errors, even on failure.
        if self.output.terminal or not self.pending_quota_error or not self.quota_eligible():
            return
        if self.task["provider"] == "codex" or (self.claude_window_rejected and not self.claude_assignment_done):
            self.output.error_code = "quota_exhausted"
            self.output.error = self.pending_quota_error

    def dispatch(self, event):
        if self.adapter:
            if not event.get("method") and ("result" in event or "error" in event):
                if event.get("id") in self.callbacks:
                    self.rpc_response(event)
                # A duplicate/late response is not a server request. Never
                # answer responses or route them into permission handling.
            else:
                self.adapter.feed(event)
            return
        if self.task["provider"] == "codex":
            self.codex(event)
        else:
            self.claude(event)

    def codex(self, event):
        method, params = event.get("method"), event.get("params", {})
        current_thread = self.output.session_id and params.get("threadId") == self.output.session_id
        if not method and event.get("id") in self.callbacks:
            self.rpc_response(event)
        elif method == "turn/started" and current_thread and self.turn_id is None:
            self.codex_turn_started(params.get("turn", {}).get("id"))
        elif method in {"item/commandExecution/requestApproval", "item/fileChange/requestApproval", "item/permissions/requestApproval"}:
            if params.get("threadId") != self.output.session_id:
                self.unknown(event)
                return
            def reply(value):
                allow = value["decision"] == "allow"
                if method == "item/permissions/requestApproval":
                    result = {"permissions": params.get("permissions", {}) if allow else {}, "scope": "session" if value["scope"] == "session" else "turn"}
                else:
                    rejection = "cancel" if params.get("availableDecisions") and "decline" not in params["availableDecisions"] else "decline"
                    result = {"decision": ("acceptForSession" if value["scope"] == "session" else "accept") if allow else rejection}
                self.send({"id": event["id"], "result": result})
            available = params.get("availableDecisions")
            scopes = ["once"]
            if method == "item/permissions/requestApproval" or not available or "acceptForSession" in available:
                scopes.append("session")
            self.broker.request(event["id"], self.output.session_id, {"method": method, **params}, reply, scopes=scopes)
        elif method in {"item/tool/requestUserInput", "mcpServer/elicitation/request"}:
            if params.get("threadId") != self.output.session_id:
                self.unknown(event)
                return
            kind = "codex-question" if method == "item/tool/requestUserInput" else "elicitation"
            self.broker.request(event["id"], self.output.session_id, {"method": method, **params},
                                lambda value: self.send({"id": event["id"], "result": value["response"]}),
                                interaction=kind, user_required=kind == "elicitation")
        elif method == "serverRequest/resolved":
            self.broker.withdraw(params.get("requestId"), "resolved_by_native")
        elif method == "item/completed" and params.get("item", {}).get("type") == "agentMessage":
            if current_thread and not self.output.terminal:
                item = params["item"]
                self.output.content = item.get("text", "")
                if item.get("questions"):
                    questions = item.get("questions", [])
                    self.output.content += "\nNative questions: " + json.dumps(questions, ensure_ascii=False)
                    turn_id = params.get("turnId") or self.turn_id
                    def answer(value):
                        if not turn_id:
                            raise SwarmError("native_turn_unavailable", "No active native turn for this question; inspect and resume the original conversation after it ends")
                        self.command("turn/steer", {"threadId": self.output.session_id, "expectedTurnId": turn_id,
                                     "input": [{"type": "text", "text": "Answer to native question " + str(item.get("id")) + ":\n" + value["response"]["text"]}]})
                    self.broker.request("async:" + str(item.get("id")), self.output.session_id, params, answer,
                                        interaction="codex-async-question")
        elif method in ("turn/completed", "error"):
            if not current_thread or self.output.terminal:
                return
            turn = params.get("turn", {}) if method == "turn/completed" else params
            turn_id = turn.get("id") if method == "turn/completed" else params.get("turnId")
            error = turn.get("error")
            quota = isinstance(error, dict) and error.get("codexErrorInfo") == "usageLimitExceeded"
            # Only quota evidence needs an exact turn match. An ordinary completion
            # can carry a different turn ID from the original acknowledgement.
            if method == "error":
                if self.turn_id and turn_id == self.turn_id:
                    self.pending_quota_error = str(error) if quota and params.get("willRetry") is False and self.quota_eligible() else None
                return
            if quota and turn.get("status") == "failed" and self.turn_id and turn_id:
                if turn_id != self.turn_id:
                    return
                if self.quota_eligible():
                    self.output.error_code = "quota_exhausted"
            self.output.terminal = True
            self.output.cancelled = turn.get("status") == "interrupted"
            self.output.error = None if turn.get("status") == "completed" else str(error or turn.get("status"))
            self.finish_turn()
        elif method and "id" in event:
            self.unknown(event)

    def codex_turn_started(self, turn):
        if self.ready and not self.turn_done.is_set() and isinstance(turn, str) and turn and turn != self.turn_id:
            self.turn_id = turn
            self.pending_quota_error = None

    def claude(self, event):
        if event.get("type") == "control_response" and event.get("response", {}).get("request_id") == "autoswarm_initialize":
            if event["response"].get("subtype") == "error":
                raise SwarmError("native_control_error", str(event["response"]))
            self.continue_turn(self.initial_prompt())
        elif event.get("type") == "control_response" and event.get("response", {}).get("request_id") in self.control_errors:
            callback = self.control_errors.pop(event["response"]["request_id"])
            if event["response"].get("subtype") == "error":
                callback(event["response"])
        elif event.get("type") == "control_request":
            request = event.get("request", {})
            def respond(response):
                self.send({"type": "control_response", "response": {"subtype": "success", "request_id": event["request_id"], "response": response}})
            if request.get("subtype") == "elicitation":
                self.broker.request(event["request_id"], self.output.session_id, request,
                                    lambda value: respond(value["response"]), interaction="elicitation", user_required=True)
                return
            if request.get("subtype") == "can_use_tool" and request.get("tool_name") == "AskUserQuestion":
                def answer(value):
                    body = value["response"]
                    if body.get("action") == "cancel":
                        respond({"behavior": "deny", "message": "The question was declined in the parent conversation"})
                    else:
                        respond({"behavior": "allow", "updatedInput": {**request.get("input", {}), "answers": body["answers"]}})
                self.broker.request(event["request_id"], self.output.session_id, request, answer, interaction="claude-question")
                return
            if request.get("subtype") != "can_use_tool":
                # Opaque dialog kinds are not advertised. Native protocol
                # forbids inventing a cancelled settlement for unknown kinds.
                self.unknown(event, control=True)
                return
            def reply(value):
                response = {"behavior": value["decision"]}
                if value["decision"] == "allow":
                    response["updatedInput"] = request["input"]
                    if value["scope"] == "session":
                        response["updatedPermissions"] = [{**item, "destination": "session"} for item in request.get("permission_suggestions", []) if item.get("type") in {"addRules", "addDirectories"}]
                else:
                    response["message"] = value["message"] or "The approval was declined in the parent conversation"
                self.send({"type": "control_response", "response": {"subtype": "success", "request_id": event["request_id"], "response": response}})
            scopes = ["once"]
            if any(item.get("type") in {"addRules", "addDirectories"} for item in request.get("permission_suggestions", [])):
                scopes.append("session")
            self.broker.request(event["request_id"], self.output.session_id, request, reply, scopes=scopes)
        elif event.get("type") == "control_cancel_request":
            self.broker.withdraw(event.get("request_id"))
        else:
            if event.get("parent_tool_use_id") is not None:
                return
            scoped = event.get("type") in ("assistant", "rate_limit_event", "result") or event.get("subtype") == "api_retry"
            if (scoped and self.output.session_id
                    and event.get("session_id", self.output.session_id) != self.output.session_id):
                return
            self.session(event.get("session_id") or self.output.session_id)
            if event.get("type") == "rate_limit_event" and self.quota_eligible():
                info = event.get("rate_limit_info")
                rejected = isinstance(info, dict) and info.get("status") == "rejected"
                self.claude_credits_rejected = rejected and info.get("errorCode") == "credits_required"
                self.claude_window_rejected = (
                    self.claude_credits_rejected or rejected and info.get("rateLimitType") in (
                        "five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet", "overage")
                )
                if not self.claude_window_rejected:
                    self.pending_quota_error = None
            elif event.get("type") == "system" and event.get("subtype") == "api_retry":
                self.claude_window_rejected = False
                self.claude_credits_rejected = False
                self.pending_quota_error = None
            elif event.get("type") == "result" and not self.output.terminal:
                self.output.terminal = True
                reason = event.get("terminal_reason")
                self.output.cancelled = reason in ("aborted_streaming", "aborted_tools")
                last_message = self.output.content
                self.output.content = event.get("result", "")
                self.output.permission_denials = event.get("permission_denials", [])
                if event.get("is_error"):
                    error = event.get("errors") or self.output.content
                    # Claude reports API failures under "success". A 429 alone can be transient.
                    if (self.claude_window_rejected and not self.claude_assignment_done
                            and self.quota_eligible() and self.claude_prompt_matches(event)
                            and (self.pending_quota_error or self.claude_credits_rejected and reason == "blocking_limit")
                            and event.get("is_error") is True and event.get("subtype") == "success"
                            and event.get("api_error_status") in (None, 429) and reason in (None, "api_error", "blocking_limit")
                            and not self.output.permission_denials):
                        self.output.error_code = "quota_exhausted"
                        self.output.content = last_message
                        error = error or self.pending_quota_error or "Claude Code reported exhausted subscription credits"
                    error = error or event.get("subtype")
                    self.output.error = error if isinstance(error, str) else json.dumps(error, ensure_ascii=False)
                with self.claude_lock:
                    inserted, self.claude_inserted = self.claude_inserted, False
                    if inserted:
                        # Input written during this turn may still be queued; a follow-up
                        # turn then starts at once (system init). Otherwise settle.
                        self.claude_followup = threading.Timer(CLAUDE_FOLLOWUP_GRACE, self.claude_settle)
                        self.claude_followup.daemon = True
                        self.claude_followup.start()
                        return
                self.finish_turn()
            elif event.get("type") == "system" and event.get("subtype") == "init":
                with self.claude_lock:
                    if self.claude_followup is not None:
                        self.claude_followup.cancel()
                        self.claude_followup = None
                        # A queued follow-up can fail after the assignment already succeeded.
                        if not self.output.error or self.output.cancelled:
                            self.claude_assignment_done = True
                        self.reset_output()
            elif event.get("type") == "assistant" and not self.output.terminal:
                blocks = event.get("message", {}).get("content", [])
                text = "".join(block.get("text", "") for block in blocks if isinstance(block, dict) and block.get("type") == "text")
                if event.get("error") == "rate_limit":
                    if self.quota_eligible() and self.claude_prompt_matches(event) and not event.get("aborted"):
                        self.pending_quota_error = text or "Claude Code usage limit reached"
                    return
                self.pending_quota_error = None
                if text:
                    self.output.content = text

    def claude_prompt_matches(self, event):
        identifiers = event.get("user_message_uuids")
        if isinstance(identifiers, list) and identifiers:
            return self.claude_prompt_uuid in identifiers
        return event.get("user_message_uuid") in (None, self.claude_prompt_uuid)

    def http(self, method, path, body=None, *, timeout=None, stream=False):
        from .hosts import _http, open_http
        try:
            self.broker.check_reply()
            parent = {"endpoint": self.endpoint}
            if path not in {"/global/health", "/doc"}:
                parent["workspace"] = self.task["workspace"]
            self.progress(self.phase, http_method=method, http_path=path)
            return (open_http if stream else _http)(parent, method, path, body, timeout=timeout)
        except urllib.error.HTTPError as error:
            code = "native_server_auth_failed" if error.code in {401, 403} else "native_protocol_error" if error.code in {404, 405} else "native_http_error"
            evidence = error.read().decode("utf-8", errors="replace")
            raise SwarmError(code, f"OpenCode {self.phase}: {method} {path} returned HTTP {error.code}: {evidence}") from error

    def stage(self, phase, **details):
        self.phase = phase
        self.progress(phase, **details)

    def handshake(self):
        self.stage("startup", endpoint=self.endpoint)
        while self.process.poll() is None and not self.broker.closed.is_set():
            try:
                # One readiness poll must yield even if a cold native server
                # accepts a socket before it can answer. Only this idempotent
                # GET is retried; there is no total startup or task deadline.
                health = self.http("GET", "/global/health", timeout=0.5)
                if not isinstance(health, dict) or health.get("healthy") is not True:
                    raise SwarmError("native_protocol_error", "OpenCode health endpoint did not return healthy=true; inspect stdout.log and stderr.log")
                break
            except (urllib.error.URLError, TimeoutError) as error:
                reason = getattr(error, "reason", error)
                if not isinstance(reason, TimeoutError) and getattr(reason, "errno", None) not in {errno.ECONNREFUSED, 10061}:
                    raise
                self.progress("startup", endpoint=self.endpoint, diagnostic=str(reason))
                self.broker.closed.wait(0.1)
        else:
            raise SwarmError("native_start_failed", "OpenCode exited before its HTTP service was ready; inspect stdout.log and stderr.log")
        self.stage("handshake", native_version=health.get("version"), diagnostic=None)
        spec = self.http("GET", "/doc")
        paths = spec.get("paths", {}) if isinstance(spec, dict) else {}
        required = {"/session": "post", "/session/{sessionID}/message": "post", "/event": "get", "/permission/{requestID}/reply": "post"}
        missing = [path for path, method in required.items() if method not in paths.get(path, {})]
        if missing:
            raise SwarmError("native_protocol_error", "OpenCode's advertised API does not support this adapter: " + ", ".join(missing) + ". Check the actual CLI version and update AutoSwarm; do not reinstall authentication.")

    def opencode_event(self, event):
        try:
            self.opencode_dispatch(event)
        except (SwarmError, KeyError, TypeError, AttributeError) as error:
            self.broker.unsupported(None, {"event": event, "bridge_error": str(error)})

    def opencode_dispatch(self, event):
        props = event.get("properties", {})
        if props.get("sessionID") != self.output.session_id:
            return
        kind = event.get("type")
        if kind in ("message.updated", "message.part.updated"):
            self.opencode_observe(kind, props)
        elif kind == "permission.asked":
            def reply(value):
                self.http("POST", "/permission/" + urllib.parse.quote(props["id"], safe="") + "/reply", {"reply": ("always" if value["scope"] == "session" else "once") if value["decision"] == "allow" else "reject", "message": value["message"]})
            self.broker.request(props["id"], self.output.session_id, props, reply, scopes=["once", "session"])
        elif event.get("type") == "question.asked":
            def answer(value):
                body = value["response"]
                base = "/question/" + urllib.parse.quote(props["id"], safe="")
                result = self.http("POST", base + ("/reject" if body.get("action") == "cancel" else "/reply"),
                                   None if body.get("action") == "cancel" else {"answers": body["answers"]})
                if result is False:
                    raise SwarmError("native_answer_rejected", "OpenCode did not accept the question answer")
            self.broker.request(props["id"], self.output.session_id, props, answer, interaction="opencode-question")
        elif event.get("type") in {"permission.replied", "question.replied", "question.rejected"}:
            self.broker.withdraw(props.get("requestID"), "resolved_by_native")
        elif event.get("type", "").endswith((".asked", ".requested")):
            self.broker.unsupported(props.get("id"), event)

    def opencode_observe(self, kind, props):
        with self.opencode_lock:
            if self.opencode_progress is None:
                return
            parents, steps = self.opencode_progress
            if kind == "message.updated":
                info = props.get("info", {})
                if info.get("sessionID") == self.output.session_id and info.get("role") == "assistant" and isinstance(info.get("id"), str):
                    parents[info["id"]] = info.get("parentID")
                    if len(parents) > 64:
                        parents.pop(next(iter(parents)))
            else:
                part = props.get("part", {})
                if part.get("sessionID") == self.output.session_id and isinstance(part.get("messageID"), str):
                    step = opencode_step(part)
                    if step:
                        steps.append((part["messageID"], step))

    def opencode_checkpoint(self, info, parts):
        if self.checkpoint is None:
            return
        # The POST yields the exact assistant message for this request. Keep
        # preceding tool rounds only when their assistant shares its user parent.
        with self.opencode_lock:
            parents, steps = self.opencode_progress
            parent = info.get("parentID")
            for message, step in steps:
                if message == info.get("id") or parent and parents.get(message) == parent:
                    self.checkpoint._step(*step)
        for part in parts:
            if part.get("sessionID", self.output.session_id) == self.output.session_id:
                step = opencode_step(part)
                if step:
                    self.checkpoint._step(*step)

    def opencode(self):
        try:
            self.handshake()
            self.stage("session")
            session = self.task.get("native_session_id")
            if not session:
                body = {"title": self.task.get("native_options", {}).get("title", "AutoSwarm child")}
                session = self.http("POST", "/session", body)["id"]
            else:
                self.http("GET", "/session/" + urllib.parse.quote(session, safe=""))
            self.session(session)
            from .selection import validate_opencode_effort
            validate_opencode_effort(self)
            self.stream = self.http("GET", "/event", stream=True)
            if "text/event-stream" not in self.stream.headers.get("Content-Type", ""):
                raise SwarmError("native_protocol_error", "OpenCode /event did not return an SSE stream")

            def events():
                data = []
                try:
                    for raw in self.stream:
                        line = raw.decode("utf-8").rstrip("\r\n")
                        if line.startswith("data:"):
                            data.append(line[5:].lstrip())
                        elif not line and data:
                            event = json.loads("\n".join(data))
                            if getattr(self, "tap", None):
                                self.tap.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                            self.opencode_event(event)
                            data = []
                    if not self.finished.is_set() and not self.broker.closed.is_set():
                        raise SwarmError("native_events_disconnected", "OpenCode permission event stream disconnected")
                except Exception as error:
                    if not self.broker.closed.is_set() and not self.finished.is_set():
                        self.broker.errors.append(str(error))

            threading.Thread(target=events, daemon=True).start()
            self.stage("execution")
            self.ready = True
            text = self.initial_prompt()
            from .attachments import images
            self.opencode_prompt(text, images(self.next_attachments))
            self.next_attachments = []
        except Exception as error:
            self.output.error = str(error)
            self.output.error_code = getattr(error, "code", "native_connection_failed" if isinstance(error, OSError) else "native_protocol_error")
            self.finish_turn()

    def opencode_prompt(self, text, images=()):
        try:
            from .attachments import data
            session = self.output.session_id
            # Images as OpenCode keeps a pasted one: a file part with its data URL.
            body = {"parts": [{"type": "text", "text": text}, *({"type": "file", "mime": item["mime"], "filename": item["name"],
                                                                  "url": f"data:{item['mime']};base64,{data(item)}"} for item in images)]}
            for key, value in self.task.get("native_options", {}).items():
                if key == "model":
                    if "/" not in value:
                        raise SwarmError("invalid_model", "OpenCode models use provider/model syntax")
                    provider, model = value.split("/", 1)
                    body[key] = {"providerID": provider, "modelID": model}
                elif key in {"agent", "variant"}:
                    body[key] = value
            if self.checkpoint is not None:
                with self.opencode_lock:
                    self.opencode_progress = ({}, deque(maxlen=96))
            response = self.http("POST", "/session/" + urllib.parse.quote(session, safe="") + "/message", body)
            info = response.get("info", {})
            if info.get("sessionID") not in {None, session} or info.get("role") != "assistant":
                raise SwarmError("native_response_mismatch", "OpenCode did not return this session's assistant message")
            parts = response.get("parts", [])
            self.output.content = "\n".join(part.get("text", "") for part in parts if part.get("type") == "text")
            self.output.finish_reason = info.get("finish")
            error = info.get("error")
            quota = info.get("sessionID") == session and bool(session) and self.quota_eligible() and opencode_http_quota(error)
            self.output.terminal = quota or info.get("finish") == "stop"
            self.output.error = str(error) if error else None
            if quota:
                self.opencode_checkpoint(info, parts)
                self.output.error_code = "quota_exhausted"
        except Exception as error:
            self.output.error = str(error)
            self.output.error_code = getattr(error, "code", "native_connection_failed" if isinstance(error, OSError) else "native_protocol_error")
        finally:
            with self.opencode_lock:
                self.opencode_progress = None
            self.finish_turn()

    def close(self):
        self.finished.set()
        self.broker.close()
        if not self.process.stdin.closed:
            self.end_input()
