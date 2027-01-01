"""Role decisions against an immutable snapshot. No installed agents required."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from autoswarm import dispatch, selection
from autoswarm.records import Records, SwarmError, write_json


NOW = 1800000000
WEEK = 7 * 86400
LEAD = {"tool": "lead", "effort": "high"}
CODEX = {"tool": "codex", "family": "sol", "effort": "high"}
AGY = {"tool": "agy", "family": "neon", "effort": "xhigh"}
THIRD = {"tool": "agy", "family": "opus", "effort": "high"}


def pool(left, remaining=.5):
    return {"weekly": {"left": left, "reset": NOW + WEEK * remaining if remaining else None}}


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.role = {"id": "work", "name": "执行", "pick": "spare", "fallback": "ask", "models": [CODEX, LEAD, AGY]}
        self.settings = {
            "roles": [self.role], "ask_first": "Ask before publishing.",
            "tools": {key: {"billing": "plan", "enabled": True} for key in ("agy", "codex")},
            "limits": {"gemini": {"stop_weekly": 5, "stop_5h": 10}},
        }
        self.config = {"dispatch": self.settings}
        self.data = {
            "codex": {"models": ["gpt-6.9-sol", "gpt-6.10-sol"], "pools": {"codex": pool(70, .9)}},
            "agy": {"models": ["gemini-4-neon-xhigh", "gemini-5-neon-high", "claude-opus-5-high"],
                    "pools": {"gemini": pool(33, .2), "3p": pool(61)}},
        }
        clock = patch("autoswarm.dispatch.time.time", return_value=NOW)
        reader = patch("autoswarm.dispatch_inputs.read", return_value=self.data)
        self.read = reader.start()
        clock.start()
        self.addCleanup(reader.stop)
        self.addCleanup(clock.stop)

    def choose(self):
        return dispatch.preview(self.config, "执行")

    def test_spare_ranks_external_peers_only_and_keeps_lead_slot(self):
        rows = self.choose()["candidates"]
        self.assertEqual([c["tool"] for c in rows], ["agy", "lead", "codex"])
        self.assertEqual(rows[0]["model"], "gemini-4-neon-xhigh")
        self.assertIsNone(rows[0]["effort"])
        self.assertEqual((rows[2]["model"], rows[2]["effort"]), ("gpt-6.10-sol", "high"))
        self.assertEqual((rows[0]["weekly_spare"], rows[2]["weekly_spare"]), (13, -20))
        self.role["pick"] = "order"
        self.assertEqual(self.choose()["candidates"][0]["tool"], "codex")
        self.role["models"] = [dict(CODEX, priority=2), dict(AGY, priority=3), dict(THIRD, priority=1)]
        self.assertEqual(self.choose()["candidates"][0]["pool"], "3p")

    def test_tied_spare_stable_and_unknown_reset_scored_as_zero(self):
        self.data["codex"]["pools"]["codex"] = pool(63)
        self.assertEqual(self.choose()["candidates"][0]["tool"], "codex")
        self.data["codex"]["pools"]["codex"] = pool(60, None)
        self.assertEqual(self.choose()["candidates"][-1]["weekly_spare"], 0)

    def test_limits_are_per_window_and_per_pool(self):
        self.role["models"] = [AGY, THIRD]
        self.role["pick"] = "order"
        values = self.data["agy"]["pools"]["gemini"] = pool(5)
        values["five_hour"] = {"left": 10}
        self.assertEqual(self.choose()["candidates"][0]["pool"], "gemini")
        values["five_hour"]["left"] = 9.99
        self.assertEqual(self.choose()["candidates"][0]["pool"], "3p")
        values["five_hour"]["left"] = 100
        values["weekly"]["left"] = 4.99
        self.assertEqual(self.choose()["candidates"][1]["reason"], "below_limit")
        self.data["agy"]["pools"]["3p"] = pool(1)
        self.assertEqual(self.choose()["decision"], "external")

    def test_missing_or_stale_quota_and_disabled_model(self):
        self.role["models"] = [CODEX, AGY]
        self.data["codex"]["pools"] = {}
        self.data["agy"]["pools"]["gemini"]["stale"] = True
        result = self.choose()
        self.assertEqual(result["decision"], "ask")
        self.assertEqual([c["reason"] for c in result["candidates"]], ["unknown_quota", "stale"])
        self.settings["tools"]["codex"]["models_off"] = ["sol"]
        self.settings["tools"]["agy"]["enabled"] = False
        self.role["fallback"] = "lead"
        result = self.choose()
        self.assertTrue(result["fallback"])
        self.assertEqual(result["decision"], "lead")
        self.assertEqual([c["reason"] for c in result["candidates"]], ["model_disabled", "disabled"])
        self.read.assert_called_with(self.config, ["codex"])

    def test_explicit_runs_check_resolved_model_and_hard_limit(self):
        task = {"provider": "antigravity", "native_options": {"model": "gemini-4-neon-xhigh"}}
        self.data["agy"]["pools"]["gemini"] = pool(4)
        with self.assertRaisesRegex(SwarmError, "below_limit"):
            dispatch.check_named(self.config, task, allow_unknown=True)
        self.data["agy"]["pools"] = {}
        with self.assertRaisesRegex(SwarmError, "unknown_quota"):
            dispatch.check_named(self.config, task)
        dispatch.check_named(self.config, task, allow_unknown=True)
        self.settings["tools"]["agy"]["billing"] = "metered"
        with self.assertRaisesRegex(SwarmError, "allow-metered"):
            dispatch.check_named(self.config, task, allow_unknown=True)
        dispatch.check_named(self.config, task, allow_metered=True)

    def test_antigravity_acp_controls_use_model_and_effort_from_selected_id(self):
        row = self.choose()["candidates"][0]
        events = []
        def answer(method, params, handler):
            self.assertEqual(method, "session/set_config_option")
            events.append((params["configId"], params["value"]))
            handler({})

        task = {"provider": row["provider"], "native_options": {"model": row["model"]}}
        native = SimpleNamespace(task=task, output=SimpleNamespace(session_id="fixture"), request=answer)
        catalog = {"models": {"availableModels": [{"modelId": "gemini-4-neon-xhigh"}]},
                   "configOptions": [{"id": "model", "options": [{"value": "gemini-4-neon"}]},
                                     {"id": "thought_level", "options": [{"value": "xhigh"}]}]}
        selection.configure_acp(native, catalog, lambda: events.append("ready"))
        self.assertEqual(events, [("model", "gemini-4-neon"), ("thought_level", "xhigh"), "ready"])
        events.clear()
        catalog["configOptions"][0]["options"] = [{"value": "gemini-4-neon-xhigh"}]
        selection.configure_acp(native, catalog, lambda: events.append("ready"))
        self.assertEqual(events, [("model", "gemini-4-neon-xhigh"), "ready"])

    def test_import_preserves_config_and_bad_import_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            records = Records(tmp)
            source = Path(tmp) / "roles.json"
            write_json(records.home / "config.json", {"approvals": {"delegate": False}})
            source.write_text(json.dumps(dict(self.settings, keep_days=1)), encoding="utf-8-sig")
            dispatch.import_settings(records, source)
            saved = records.config()
            self.assertEqual(saved["dispatch"], self.settings)
            self.assertEqual(saved["approvals"], {"delegate": False})
            self.role["models"] = [dict(CODEX, priority=0)]
            write_json(source, self.settings)
            with self.assertRaises(SwarmError):
                dispatch.import_settings(records, source)
            self.assertEqual(records.config(), saved)
            self.assertEqual(dispatch.preview({})["roles"], [])
            with self.assertRaisesRegex(SwarmError, "unique role"):
                dispatch.preview(saved, "missing")
            self.read.assert_not_called()
