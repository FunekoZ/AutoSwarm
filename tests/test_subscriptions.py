"""Offline peers for the Copilot SDK frames and Kimi Code KAP quota paths."""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from autoswarm import dispatch_inputs, platform, subscriptions


PEER = r'''
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

fixture, marker, *args = sys.argv[1:]
fixture = json.loads(Path(fixture).read_text(encoding="utf-8"))
marker = Path(marker)
marker.write_text(str(os.getpid()), encoding="utf-8")


def record(value):
    with marker.open("a", encoding="utf-8") as output:
        output.write("\n" + value)


def read_frame():
    length = int(sys.stdin.buffer.readline().split(b":", 1)[1])
    assert sys.stdin.buffer.readline() == b"\r\n"
    return json.loads(sys.stdin.buffer.read(length))


def send_frame(value):
    raw = json.dumps(value).encode()
    sys.stdout.buffer.write(b"Content-Length: %d\r\n\r\n" % len(raw) + raw)
    sys.stdout.buffer.flush()


if args == ["--headless", "--no-auto-update", "--stdio"]:
    for method in ("connect", "account.getQuota"):
        request = read_frame()
        assert request["jsonrpc"] == "2.0" and request["method"] == method
        if method == "account.getQuota":
            assert request["params"] == {"cachePolicy": "refresh"}
        record(method)
        send_frame({"jsonrpc": "2.0", "method": "diagnostic", "params": {}})
        send_frame({"jsonrpc": "2.0", "id": request["id"], "result": fixture[method]})
    time.sleep(60)
elif args == ["web", "--host", "127.0.0.1", "--port", "0", "--no-open", "--json"]:
    assert os.environ["KIMI_CODE_NO_AUTO_UPDATE"] == "1"
    assert os.environ["KIMI_CODE_UPDATE_REEXEC"] == "1"
    token = "a" * 43
    if fixture.get("stall"):
        print("private CLI diagnostic", file=sys.stderr, flush=True)
        time.sleep(60)

    class Peer(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.headers["Authorization"] == "Bearer " + token
            record(self.path)
            if fixture.get("redirect"):
                self.send_response(307)
                self.send_header("Location", "/private")
                self.end_headers()
                return
            raw = json.dumps({"code": 0, "data": fixture[self.path]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with HTTPServer(("127.0.0.1", 0), Peer) as server:
        origin = fixture.get("origin", "http://127.0.0.1:%d" % server.server_port)
        print(json.dumps({"origin": origin, "token": token, "kimi_agent_protocol_version": "1.0.0"}), flush=True)
        server.serve_forever()
else:
    raise ValueError(args)
'''


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.peer = self.root / "native-peer.py"
        self.peer.write_text(PEER, encoding="utf-8")
        self.fixture = self.root / "fixture.json"
        self.marker = self.root / "calls.txt"
        self.command = [sys.executable, str(self.peer), str(self.fixture), str(self.marker)]
        self.now = int(time.time())
        self.reset = self.now + 3600
        self.reset_iso = datetime.fromtimestamp(self.reset, timezone.utc).isoformat()
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith(("KIMI_", "COPILOT_")) and key != "AUTOSWARM_KIMI_QUOTA_FILE"}
        environment["COPILOT_HOME"] = str(self.root)
        isolated = patch.dict(os.environ, environment, clear=True)
        isolated.start()
        self.addCleanup(isolated.stop)

    def read(self, tool, fixture):
        self.fixture.write_text(json.dumps(fixture), encoding="utf-8")
        return subscriptions.read(tool, self.command)

    def calls(self):
        pid, *calls = self.marker.read_text(encoding="utf-8").splitlines()
        self.assertIsNone(platform.identity(int(pid)), "The quota probe process should have stopped")
        return calls

    def copilot(self, **snapshot_fields):
        snapshot = {"entitlementRequests": 500, "isUnlimitedEntitlement": False,
                    "remainingPercentage": 23.5, "resetDateEpochMs": self.reset * 1000, **snapshot_fields}
        return {"connect": {"protocolVersion": 4}, "account.getQuota": {
            "details": {"provider": "copilot", "snapshots": {"premium_interactions": snapshot}},
            "quotaSnapshots": {"premium_interactions": {"resetDate": self.now}},
            "meters": [],
        }}

    def kimi(self, **windows):
        return {
            "/api/v1/config": {
                "default_model": "kimi-code/example",
                "providers": {"managed:kimi-code": {
                    "type": "kimi", "base_url": "https://api.kimi.com/coding/v1", "has_api_key": True,
                }},
                "models": {
                    "kimi-code/example": {"provider": "managed:kimi-code", "model": "example"},
                    "alternate/example": {"provider": "alternate", "model": "example", "has_api_key": True},
                },
            },
            "/api/v1/oauth/usage?provider=managed%3Akimi-code": {"kind": "ok", "quota": {
                "extraUsage": {"balanceCents": 1000},
                "usages": {key: {"usedRatio": ratio, "resetAt": self.reset_iso} for key, ratio in windows.items()},
            }},
        }

    def test_copilot_refreshes_only_quota_and_reads_monthly(self):
        pools, errors = self.read("copilot", self.copilot())
        self.assertEqual(errors, [])
        self.assertEqual(pools["copilot"]["monthly"], {"left": 23.5, "reset": self.reset})
        self.assertIsNone(pools["copilot"]["five_hour"])
        self.assertIsNone(pools["copilot"]["weekly"])
        self.assertEqual(self.calls(), ["connect", "account.getQuota"])

    def test_copilot_uses_reported_meters_and_preserves_zero(self):
        fixture = self.copilot(remainingPercentage=0, hasQuota=False)
        fixture["account.getQuota"]["meters"] = [
            {"id": "premium_interactions", "windowDuration": "P1M", "percentRemaining": 0,
             "resetsAt": self.reset_iso, "unlimited": False},
            {"id": "chat", "windowDuration": "P1W", "percentRemaining": 1,
             "resetsAt": self.reset_iso, "unlimited": False},
            {"id": "premium_interactions", "windowDuration": [], "percentRemaining": 0,
             "resetsAt": self.reset_iso, "unlimited": False},
        ]
        pools, errors = self.read("copilot", fixture)
        self.assertEqual(errors, [])
        self.assertEqual(pools["copilot"]["monthly"]["left"], 0)
        self.assertIsNone(pools["copilot"]["weekly"])

    def test_copilot_unknown_for_legacy_estimated_unlimited_or_expired(self):
        legacy = {"connect": {"protocolVersion": 3}, "account.getQuota": {
            "quotaSnapshots": {"premium_interactions": {"remainingPercentage": 75, "resetDate": self.reset_iso}},
        }}
        for fixture in (legacy, self.copilot(resetDateEstimated=True),
                        self.copilot(isUnlimitedEntitlement=True), self.copilot(resetDateEpochMs=self.now * 1000)):
            with self.subTest(snapshot=fixture):
                pools, errors = self.read("copilot", fixture)
                self.assertEqual(pools, {})
                self.assertTrue(errors)
                self.assertEqual(self.calls(), ["connect", "account.getQuota"])

    def test_kimi_reads_rolling_and_monthly_allowances_for_verified_models(self):
        pools, errors = self.read("kimi", self.kimi(limit5h=0.35, limit7d=1, monthTotal=0.4, monthCode=0.25))
        self.assertEqual(errors, [])
        self.assertEqual(pools["kimi"], {"five_hour": {"left": 65, "reset": self.reset},
                                        "weekly": {"left": 0, "reset": self.reset},
                                        "monthly": {"left": 60, "reset": self.reset},
                                        "stale": False, "models": ["kimi-code/example"]})
        self.assertEqual(self.calls(), ["/api/v1/config", "/api/v1/oauth/usage?provider=managed%3Akimi-code"])

    def test_kimi_unverifiable_window_cannot_admit_dispatch(self):
        pools, errors = self.read("kimi", self.kimi(limit5h=0, limit7d=0.2, monthCode=0.25))
        self.assertTrue(errors)
        self.assertTrue(pools["kimi"]["stale"])
        self.assertEqual(pools["kimi"]["weekly"]["left"], 80)
        self.assertIsNone(pools["kimi"]["five_hour"])
        self.assertIsNone(pools["kimi"]["monthly"])

    def test_custom_backend_does_not_borrow_subscription(self):
        with patch.dict(os.environ, {"COPILOT_PROVIDER_BASE_URL": "https://example.invalid"}):
            pools, errors = self.read("copilot", self.copilot())
            self.assertEqual(pools, {})
            self.assertTrue(errors)
            self.assertFalse(self.marker.exists())
        (self.root / "providers.json").write_text("custom configuration", encoding="utf-8")
        pools, errors = self.read("copilot", self.copilot())
        self.assertEqual(pools, {})
        self.assertTrue(errors)
        self.assertFalse(self.marker.exists())
        fixture = self.kimi(limit5h=0.4)
        fixture["/api/v1/config"]["default_model"] = "alternate/example"
        pools, errors = self.read("kimi", fixture)
        self.assertEqual(pools, {})
        self.assertTrue(errors)
        self.assertEqual(self.calls(), ["/api/v1/config"])

    def test_kimi_never_sends_token_to_other_origin_or_follows_redirect(self):
        pools, errors = self.read("kimi", {"origin": "http://localhost:1"})
        self.assertEqual(pools, {})
        self.assertTrue(errors)
        self.assertEqual(self.calls(), [])
        pools, errors = self.read("kimi", {"redirect": True})
        self.assertEqual(pools, {})
        self.assertTrue(errors)
        self.assertEqual(self.calls(), ["/api/v1/config"])

    def test_kimi_timeout_closes_the_probe_and_hides_cli_diagnostic(self):
        with patch.object(subscriptions, "TIMEOUT", 1):
            pools, errors = self.read("kimi", {"stall": True})
        self.assertEqual(pools, {})
        self.assertEqual(errors, ["Kimi Code subscription probe failed"])
        self.assertEqual(self.calls(), [])

    def test_dispatch_inputs_exposes_subscription_for_the_verified_route(self):
        self.fixture.write_text(json.dumps(self.kimi(limit5h=0.6)), encoding="utf-8")
        config = {"providers": {"kimi": {"command": self.command}}}
        snapshot = dispatch_inputs.read(config, ["kimi"])["kimi"]
        self.assertEqual(snapshot["source"], "kimi-kap")
        self.assertEqual(snapshot["error"], "")
        pool = snapshot["pools"]["kimi"]
        self.assertEqual(pool["five_hour"]["left"], 40)
        self.assertTrue(dispatch_inputs.covers(pool, "kimi-code/example"))
        self.assertFalse(dispatch_inputs.covers(pool, "alternate/example"))
