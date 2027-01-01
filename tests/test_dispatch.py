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

    def test_roles_accept_old_and_new_chinese_names_without_renaming_config(self):
        names = {
            "lead": ("主智能体", "主智能体"),
            "planner": ("规划者", "方案规划"),
            "deputy": ("副手", "独立评审"),
            "secretary": ("秘书", "任务协调"),
            "frontend": ("前端和文字", "界面与文稿"),
            "hard": ("难任务", "复杂问题处理"),
            "ordinary": ("普通任务", "常规任务"),
            "mechanical": ("机械活", "批量处理"),
        }
        for role_id, (old_name, new_name) in names.items():
            for display_name in (old_name, new_name):
                with self.subTest(role=role_id, display=display_name):
                    self.settings["roles"] = [dict(self.role, id=role_id, name=display_name)]
                    choice = dispatch.preview(self.config, role_id)
                    self.assertEqual(choice["name"], display_name)
                    self.assertEqual(dispatch.preview(self.config, old_name), choice)
                    self.assertEqual(dispatch.preview(self.config, new_name), choice)
                    self.assertEqual(self.settings["roles"][0]["name"], display_name)

    def test_exact_role_ids_and_configured_names_take_priority_over_aliases(self):
        deputy = dict(self.role, id="deputy", name="复核")
        custom = dict(self.role, id="custom", name="独立评审")
        by_id = dict(self.role, id="独立评审", name="特殊任务")
        id_as_name = dict(self.role, id="other", name="deputy")
        self.settings["roles"] = [deputy, custom, by_id, id_as_name]
        self.assertEqual(dispatch.preview(self.config, "deputy")["id"], "deputy")
        self.assertEqual(dispatch.preview(self.config, "独立评审")["id"], "独立评审")
        self.settings["roles"].remove(by_id)
        self.assertEqual(dispatch.preview(self.config, "独立评审")["id"], "custom")
        self.assertEqual(dispatch.preview(self.config, "副手")["id"], "deputy")
        self.settings["roles"].append(dict(self.role, id="duplicate", name="独立评审"))
        with self.assertRaisesRegex(SwarmError, "unique role"):
            dispatch.preview(self.config, "独立评审")
        self.settings["roles"] = [custom]
        with self.assertRaisesRegex(SwarmError, "unique role"):
            dispatch.preview(self.config, "副手")

    def test_role_enablement_defaults_to_true_and_requires_boolean(self):
        for enabled in (0, 1, "false", None):
            with self.subTest(enabled=enabled), self.assertRaisesRegex(SwarmError, "enabled must be a boolean"):
                self.role["enabled"] = enabled
                dispatch.summaries(self.config)
        self.role.update(id="lead", enabled=False)
        with self.assertRaisesRegex(SwarmError, "lead role cannot be disabled"):
            dispatch.summaries(self.config)
        self.role.pop("enabled")
        self.assertEqual(dispatch.summaries(self.config)["roles"][0]["id"], "lead")

    def test_disabled_matching_role_is_not_replaced_by_an_alias(self):
        self.settings["roles"] = [dict(self.role, id="ordinary", name="Routine"),
                                  dict(self.role, id="custom", name="常规任务", enabled=False)]
        with self.assertRaises(SwarmError) as denied:
            dispatch.preview(self.config, "常规任务")
        self.assertEqual(denied.exception.code, "role_disabled")
        self.read.assert_not_called()
        self.assertEqual(dispatch.preview(self.config, "普通任务")["id"], "ordinary")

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

    def test_coordination_is_optional_and_independent_of_duties_and_eligibility(self):
        self.role.update(id="secretary", models=[AGY, CODEX])
        # No eligible Antigravity model. A preference cannot block an alternative.
        self.data["agy"]["pools"]["gemini"] = pool(0)
        original = dispatch.instructions("secretary")
        for together in (True, False):
            for group in (True, False):
                prefs = {"prefer_same_tool": together, "prefer_group_dispatch": group}
                self.role["coordination"] = prefs
                info = dispatch.role_guide(self.config, "secretary")
                self.assertEqual(info["instructions"], original)
                self.assertEqual(info["coordination"], prefs)
                advice = info.get("dispatch_advice", "")
                self.assertEqual("同一工具" in advice, together)
                self.assertEqual("整组" in advice, group)
                preview = dispatch.preview(self.config, "secretary")
                self.assertEqual(preview.get("dispatch_advice", ""), advice)
                self.assertEqual(preview["candidates"][0]["tool"], "codex")
        self.role["coordination"] = {"prefer_same_tool": "false"}
        with self.assertRaises(SwarmError):
            dispatch.role_guide(self.config, "secretary")

    def test_import_keeps_local_preferences_when_legacy_config_lacks_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            records = Records(tmp)
            source = Path(tmp) / "legacy.json"
            prefs = {"prefer_same_tool": True, "prefer_group_dispatch": False}
            self.role.update(id="secretary", what="Coordinate.", coordination=prefs, enabled=False)
            write_json(records.home / "config.json", self.config)
            self.role.pop("coordination")
            self.role.pop("enabled")
            self.role.update(what="Old text", models=[LEAD])
            write_json(source, self.settings)
            dispatch.import_settings(records, source)
            saved, = records.config()["dispatch"]["roles"]
            self.assertEqual(saved, dict(self.role, what="Coordinate.", coordination=prefs, enabled=False))
            self.role.update(coordination={"prefer_group_dispatch": True}, enabled=True)
            write_json(source, self.settings)
            dispatch.import_settings(records, source)
            self.assertEqual(records.config()["dispatch"]["roles"], [self.role])

    def test_only_known_ids_can_select_a_role_file(self):
        self.assertEqual(dispatch.instructions("../roles"), "")
        for role_id in dispatch.BUILTIN_ROLES:
            guide = dispatch.instructions(role_id)
            self.assertTrue(guide.startswith(f"## {role_id} "))
            for phrase in ("同端", "同一端", "同一工具", "整组派发", "prefer_same_tool", "prefer_group_dispatch"):
                self.assertNotIn(phrase, guide)
