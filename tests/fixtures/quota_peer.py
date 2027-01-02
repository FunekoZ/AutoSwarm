"""Deterministic native-protocol peers for runner quota tests. No model traffic."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


PROVIDER, *ARGS = sys.argv[1:]
SESSION = "fixture-session"


def emit(value):
    print(json.dumps(value), flush=True)


def notify(method, **params):
    emit({"jsonrpc": "2.0", "method": method, "params": {"sessionId": SESSION, **params}})


def provider_error(mode):
    if mode == "transient":
        return {"code": 429, "message": "Quota exhausted", "data": {"type": "rate_limit_error"}}
    if PROVIDER == "opencode":
        return {"code": -32603, "message": "Internal error", "data": {"service": "session", "errorName": "provider.quota", "status": 429}}
    if PROVIDER == "hermes":
        return {"code": -32603, "message": "Internal error", "data": {"details": "admitted_turn_failed", "error_surface": {"layer": "billing", "code": "usage_window", "retryable": True}}}
    if PROVIDER == "grok":
        return {"code": -32003, "message": "Rate limited", "data": "subscription:free-usage-exhausted: test window elapsed"}
    return {"code": -32003, "message": "Quota exceeded", "data": {"poolId": "test-plan", "meterId": "five_hour"}}


def stdio():
    for line in sys.stdin:
        message = json.loads(line)
        method, params = message.get("method"), message.get("params", {})
        if method == "initialize":
            result = {"schema": {"version": 1}} if PROVIDER == "muse" else {"protocolVersion": 1, "agentCapabilities": {}}
        elif method == "session/start":
            result = {"session": {"sessionId": SESSION}}
        elif method == "session/new":
            result = {"sessionId": SESSION}
        elif method in {"session/set_config_option", "session/set_model", "session/set_mode"}:
            result = {}
        elif method == "turn/start":
            turn = params["commandId"]
            emit({"id": message["id"], "result": {"status": "accepted", "commandId": turn, "turnId": turn}})
            notify("turn/started", commandId=turn, turnId=turn)
            notify("item/completed", item={"kind": "toolCall", "itemId": "edit", "turnId": turn, "tool": "write_file",
                                          "status": "completed", "args": '{"path":"part.txt","content":"PRIVATE"}'})
            notify("turn/completed", terminal="failed", turnId="previous", error={"kind": "authRequired"})
            notify("turn/completed", terminal="failed", turnId=turn,
                   error={"kind": "modelError", "message": "quota stopped", "retryable": False,
                          "quota": {"limitKind": "tierLimit", "resetsAtMs": 1900000000000}})
            continue
        elif method == "session/prompt":
            notify("session/update", update={"sessionUpdate": "tool_call", "toolCallId": "edit", "kind": "edit",
                                             "locations": [{"path": "part.txt"}], "status": "in_progress"})
            notify("session/update", update={"sessionUpdate": "tool_call_update", "toolCallId": "edit", "status": "completed"})
            notify("session/update", update={"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "partial"}})
            mode = params["prompt"][0]["text"].splitlines()[0]
            emit({"id": message["id"], "error": provider_error(mode)})
            continue
        else:
            continue
        emit({"id": message["id"], "result": result})


def jiuwen_process():
    if ARGS == ["--query-json", "-"]:
        print('{"data":{"global":{"tools":[]}}}', flush=True)
        return
    request = json.loads(sys.stdin.readline())
    fields = {"request_id": request["request_id"], "session_id": "process_cli_fixture_quota"}
    emit({"type": "event", **fields, "payload": {"event_type": "chat.tool_call",
          "tool_call": {"name": "write_file", "tool_call_id": "edit", "arguments": {"file_path": "part.txt"}}}})
    emit({"type": "event", **fields, "payload": {"event_type": "chat.tool_result", "tool_call_id": "edit", "success": True}})
    code = "rate_limited" if request["input"].startswith("transient") else "quota_exhausted"
    emit({"type": "result", **fields, "status": "failed", "error": {"code": code, "message": "Generic diagnostic", "retryable": False}})


class OpenCodePeer(BaseHTTPRequestHandler):
    event_open = threading.Event()

    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/global/health"):
            self.reply({"healthy": True, "version": "1.4.0"})
        elif self.path.startswith("/doc"):
            self.reply({"paths": {"/session": {"post": {}}, "/session/{sessionID}/message": {"post": {}},
                                  "/event": {"get": {}}, "/permission/{requestID}/reply": {"post": {}}}})
        elif self.path.startswith("/event"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.event_open.set()
            # Leave the stream open until the runner shuts down this server.
            threading.Event().wait(15)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        if self.path.split("?")[0] == "/session":
            self.reply({"id": SESSION})
            return
        assert self.event_open.wait(3), "AutoSwarm did not open /event"
        transient = request["parts"][0]["text"].startswith("transient")
        code = "rate_limit_exceeded" if transient else "insufficient_quota"
        self.reply({"info": {"id": "assistant", "parentID": "prompt", "role": "assistant", "sessionID": SESSION,
                             "error": {"name": "APIError", "data": {"isRetryable": transient, "statusCode": 429,
                                       "responseBody": json.dumps({"error": {"code": code}})}}},
                    "parts": [{"id": "edit", "sessionID": SESSION, "type": "tool", "tool": "write",
                               "state": {"status": "completed", "input": {"filePath": "part.txt", "content": "PRIVATE"}}}]})


if PROVIDER == "jiuwen":
    jiuwen_process()
elif PROVIDER == "opencode" and "serve" in ARGS:
    ThreadingHTTPServer(("127.0.0.1", int(ARGS[ARGS.index("--port") + 1])), OpenCodePeer).serve_forever()
else:
    stdio()
