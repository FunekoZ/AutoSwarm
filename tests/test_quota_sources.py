"""Native queries use disposable CLI peers or an in-memory Go HTTP reply."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from autoswarm import dispatch, dispatch_inputs, quota_sources


PROBE = r"""
import json
from pathlib import Path
import sys
import time

kind, *args = sys.argv[1:]
log = Path(__file__).with_suffix(".jsonl")
if args == ["usage", "--json"]:
    print(json.dumps({"provider":"openai-codex", "fetched_at":time.time(),
                      "windows":[{"label":"Session","used_percent":10,"resets_at":time.time()+500}]}))
    sys.exit(0)
if args == ["--list-models"]:
    print("model-v1-high - Model High")
    print("model-v1-low - Model Low")
    print("model-v2[a=b,c=d] - Model V2")
    sys.exit(0)
if args == ["models", "--verbose"]:
    print("vendor/native-id")
    print(json.dumps({"variants":{"deep":{}, "light":{}}, "private":"hidden"},indent=2))
    print("Private diagnostic: not a model")
    sys.exit(0)
for line in sys.stdin:
    req = json.loads(line)
    method = req["method"]
    with log.open("a",encoding="utf-8") as stream:
        print(json.dumps(method), file=stream)
    if method == "initialize":
        result = {"schema":{"version":1}} if kind == "muse" else {
            "protocolVersion":1,"agentCapabilities":{} if kind=="old" else {"quota":{}}}
    elif method == "initialized":
        continue
    elif method == "quota/status":
        result = {"pools":[{"poolId":"free","state":"available","meters":[
            {"meterId":"monthly","window":"P1M","usedPercent":36,"resetsAt":time.time()+1000000}]}]}
        if kind == "mixed":
            result["pools"].append({"poolId":"paid","meters":[]})
    elif method == "usage/read":
        assert "params" not in req
        result = {"usage":{"observedAtMs":int(time.time()*1000),
                  "window":{"usedPercent":12,"windowDurationMins":300,"resetsAtMs":int(time.time()+3000)*1000},
                  "weekly":{"usedPercent":101,"resetsAtMs":int(time.time()+50000)*1000}}}
    elif method == "model/list":
        result = {"models":[{"modelId":"ember","displayLabel":"Ember","variants":["medium","high"]}]}
    elif method == "session/new" and kind == "hermes":
        result = {"sessionId":"sample","models":{"currentModelId":"active",
                  "availableModels":[{"modelId":"active"},{"modelId":"other"}]}}
    else:
        raise AssertionError(method)
    print(json.dumps({"id":req["id"],"result":result}),flush=True)
"""


class QuotaSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.script = Path(temp.name) / "peer.py"
        self.script.write_text(PROBE, encoding="utf-8")
        env = patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith("AUTOSWARM_")}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def config(self, tool, mode=None):
        return {"providers": {tool: {"command": [sys.executable, str(self.script), mode or tool]}},
                "dispatch": {"tools": {tool: {"enabled": True, "billing": "plan"}},
                             "roles": [{"id": "work", "models": [{"tool": tool, "model": "active"}]}]}}

    def methods(self):
        return [json.loads(line) for line in self.script.with_suffix(".jsonl").read_text().splitlines()]

    def test_muse_usage_and_catalog_are_separate_sessionless_msp_requests(self):
        config = self.config("muse")
        report = dispatch_inputs.read(config, ["muse"])["muse"]
        self.assertEqual(report["pools"]["muse"]["five_hour"]["left"], 88)
        self.assertEqual(report["pools"]["muse"]["weekly"]["left"], 0)
        self.assertEqual(dispatch_inputs.model_choices(config, "muse")["models"],
                         [{"id": "ember", "label": "Ember", "efforts": ["medium", "high"]}])
        self.assertEqual(self.methods(), ["initialize", "initialized", "usage/read",
                                          "initialize", "initialized", "model/list"])

    def test_acp_requires_advertisement_and_unambiguous_plan(self):
        for mode in ("old", "mixed", "new"):
            view = dispatch.preview(self.config("codebuddy", mode), "work")
            self.assertEqual(view["candidates"][0]["reason"], "" if mode == "new" else "unknown_quota")
        self.assertEqual(self.methods(), ["initialize", "initialize", "quota/status", "initialize", "quota/status"])

    def test_hermes_usage_needs_current_model_for_assignment_but_not_desk(self):
        config = self.config("hermes")
        self.assertEqual(dispatch_inputs.read(config, ["hermes"])["hermes"]["pools"]["hermes"]["five_hour"]["left"], 90)
        self.assertFalse(self.script.with_suffix(".jsonl").exists())
        self.assertEqual(dispatch.preview(config, "work")["decision"], "external")
        config["dispatch"]["roles"][0]["models"][0]["model"] = "other"
        self.assertEqual(dispatch.preview(config, "work")["candidates"][0]["reason"], "unknown_quota")

    def test_go_only_for_matching_route_and_all_windows_must_be_valid(self):
        config = self.config("opencode")
        row = config["dispatch"]["roles"][0]["models"][0]
        with patch.object(quota_sources.http.client, "HTTPSConnection") as connect:
            self.assertEqual(dispatch.preview(config, "work")["decision"], "ask")
            connect.assert_not_called()
            os.environ["AUTOSWARM_OPENCODE_GO_KEY"] = "offline-fixture"
            response = connect.return_value.getresponse.return_value
            response.status = 200
            usage = {key: {"status": "ok", "percent": 25, "resetsAt": time.time() + 900}
                     for key in ("rolling", "weekly", "monthly")}
            response.read.return_value = json.dumps({"usage": usage}).encode()
            self.assertEqual(dispatch.preview(config, "work")["candidates"][0]["reason"], "unknown_quota")
            row["model"] = "opencode-go/test"
            self.assertEqual(dispatch.preview(config, "work")["decision"], "external")
            connect.return_value.request.assert_called_with("GET", "/inference/go/v1/usage",
                                                            headers={"Authorization": "Bearer offline-fixture"})
            usage["monthly"]["status"] = "rate-limited"
            response.read.return_value = json.dumps({"usage": usage}).encode()
            self.assertEqual(dispatch.preview(config, "work")["candidates"][0]["reason"], "below_limit")
            del usage["monthly"]
            response.read.return_value = json.dumps({"usage": usage}).encode()
            self.assertEqual(dispatch.preview(config, "work")["candidates"][0]["reason"], "unknown_quota")
            connect.return_value.close.assert_called()

    def test_native_model_ids_and_no_guessed_effort_levels(self):
        view = dispatch_inputs.model_choices(self.config("cursor"), "cursor")
        self.assertEqual([m["id"] for m in view["models"]], ["model-v1-high", "model-v1-low", "model-v2[a=b,c=d]"])
        config = self.config("opencode")
        config["providers"]["opencode"]["transport"] = "http"
        self.assertEqual(dispatch_inputs.model_choices(config, "opencode")["models"],
                         [{"id": "vendor/native-id", "label": "vendor/native-id", "efforts": ["deep", "light"]}])

    def test_invalid_override_and_profile_flags_never_fall_back(self):
        config = self.config("muse")
        os.environ["AUTOSWARM_MUSE_QUOTA_FILE"] = "relative.json"
        self.assertEqual(dispatch.preview(config, "work")["decision"], "ask")
        del os.environ["AUTOSWARM_MUSE_QUOTA_FILE"]
        config["providers"]["muse"]["command"].append("--profile=other")
        self.assertEqual(dispatch.preview(config, "work")["decision"], "ask")
        self.assertFalse(self.script.with_suffix(".jsonl").exists())
