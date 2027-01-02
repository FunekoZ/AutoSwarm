"""Exercise the dispatch editor's native model probes without any live CLI."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from autoswarm import cli, dispatch_inputs
from autoswarm.records import Records, write_json


FAKE_AGENT = r'''
import json, sys
from pathlib import Path

def trace(value):
    with Path(__file__).with_suffix(".jsonl").open("a", encoding="utf-8") as log:
        print(json.dumps(value), file=log)

args = sys.argv[1:]
trace(args)
if args == ["models"]:
    print("Private diagnostic")
    print("SomeModel-v2-ultra\tUltra")
    print("SomeModel-v2-ultra\tDuplicate")
    print("SomeModel-v2-low\tLow")
    print("bad name\tBad")
elif args == ["app-server"]:
    for line in sys.stdin:
        value = json.loads(line)
        method = value["method"]
        trace(method)
        if method == "initialize":
            result = {}
        elif method == "initialized":
            continue
        elif method == "model/list":
            assert value["params"]["includeHidden"] is False
            if value["params"].get("cursor") == "next":
                result = {"data": [{"id": "other"}, {"model": "Demo-v1"}, {"id": "invalid id"}]}
            else:
                result = {"data": [{"id": "internal", "model": "Demo-v1", "displayName": "Demo One",
                                    "supportedReasoningEfforts": [{"reasoningEffort": "ultra"}]},
                                   {"id": "secret", "hidden": True}], "nextCursor": "next"}
        else:
            raise AssertionError(method)
        print(json.dumps({"id": value["id"], "result": result}), flush=True)
elif "-p" in args:
    assert json.loads(args[args.index("--settings") + 1])["disableAllHooks"]
    request = json.loads(sys.stdin.readline())
    assert request["type"] == "control_request" and request["request"] == {"subtype": "initialize"}
    models = [{"value": "default"}, {"value": "alpha[1m]", "displayName": "Alpha",
              "supportedEffortLevels": ["low", "max"], "description": "private"}]
    print(json.dumps({"type": "control_response", "response": {"response": {"models": models}}}), flush=True)
else:
    raise AssertionError(args)
'''


class DispatchModelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.records = Records(Path(directory.name))
        script = self.records.home / "agent.py"
        script.write_text(FAKE_AGENT, encoding="utf-8")
        self.trace = script.with_suffix(".jsonl")
        self.path = self.records.home / "config.json"
        self.config = {
            "providers": {name: {"command": [sys.executable, str(script)]}
                          for name in ("codex", "antigravity", "claude-code")},
            "dispatch": {"tools": {tool: {"enabled": False, "billing": "metered"}
                                   for tool in ("codex", "agy", "claude")}},
        }
        write_json(self.path, self.config)

    def lookup(self, tool):
        args = cli.parse_args(["desk", "dispatch", "--models", tool])
        result = cli.dispatch(args, self.records)
        self.assertEqual(self.records.config(), self.config)
        self.assertEqual(list(self.records.calls()), [])
        return result

    def messages(self):
        return [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]

    def test_disabled_agy_lists_full_ids_without_usage(self):
        self.assertEqual(self.lookup("agy"), {"models": [{"id": "SomeModel-v2-ultra"}, {"id": "SomeModel-v2-low"}]})
        self.assertEqual(self.messages(), [["models"]])

    def test_codex_lists_visible_pages_without_quota(self):
        self.assertEqual(self.lookup("codex"), {"models": [
            {"id": "Demo-v1", "label": "Demo One", "efforts": ["ultra"]}, {"id": "other", "efforts": []}]})
        self.assertEqual(self.messages(), [["app-server"], "initialize", "initialized", "model/list", "model/list"])

    def test_claude_lists_aliases_and_efforts_without_hooks_or_prompt(self):
        self.assertEqual(self.lookup("claude"), {"models": [
            {"id": "alpha[1m]", "label": "Alpha", "efforts": ["low", "max"]}], "efforts": ["low", "max"]})
        self.assertEqual(len(self.messages()), 1)

    def test_missing_cli_and_timeout_do_not_expose_diagnostics(self):
        with patch.object(dispatch_inputs, "_capture", side_effect=subprocess.TimeoutExpired("private", 1)):
            self.assertEqual(self.lookup("agy"), {"models": []})
        for provider in self.config["providers"].values():
            provider["command"] = [str(self.records.home / "private")]
        write_json(self.path, self.config)
        for tool in self.config["dispatch"]["tools"]:
            with self.subTest(tool=tool):
                self.assertEqual(self.lookup(tool), {"models": []})
        self.assertFalse(self.trace.exists())

    def test_cli_rejects_other_providers_and_writes(self):
        with redirect_stderr(io.StringIO()):
            for flags in (["--models", "not-a-provider"], ["--models", "codex", "--save"]):
                with self.subTest(flags=flags), self.assertRaises(SystemExit):
                    cli.parse_args(["desk", "dispatch", *flags])
