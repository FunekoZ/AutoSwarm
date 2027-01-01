"""Exercise role dispatch through the CLI and an offline native provider."""
from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from autoswarm import cli, engine, platform
from autoswarm.records import Records, SwarmError, read_json, write_json

if __package__:
    from .autoswarm_test_support import cleanup_temporary
else:
    from autoswarm_test_support import cleanup_temporary


FIXTURE = Path(__file__).parent.resolve() / "fixtures/provider.py"
ROLE_GUIDES = Path(cli.__file__).with_name("assets") / "references/roles"
DEPUTY_GUIDE = "## deputy Review\n\nCheck the strongest counterexample."
SECRETARY_GUIDE = "## secretary 协调\n\n优先使用同一工具。\n\n按分工整组派发。"


def guide_section(role_id):
    return (ROLE_GUIDES / f"{role_id}.md").read_text(encoding="utf-8").strip()


def snapshot(left):
    return {"codex": {"models": ["gpt-6.2-sol"], "pools": {"codex": {
        "five_hour": {"left": left, "reset": int(time.time()) + 3600},
        "weekly": None, "stale": False,
    }}, "error": ""}}


class DispatchCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.trace = self.root / "native.jsonl"
        self.records = Records(self.root / "state")
        self.config_path = self.records.home / "config.json"
        self.config = {
            "providers": {"codex": {
                "command": [sys.executable, str(FIXTURE), "codex"],
                "args": ["--selection-trace=" + str(self.trace)],
            }},
            "dispatch": {
                "ask_first": "Ask before paying for a call.",
                "tools": {"codex": {"enabled": True, "name": "", "billing": "plan", "models_off": []}},
                "limits": {"codex": {"stop_5h": 1, "stop_weekly": 1}},
                "roles": [
                    {"id": "ordinary", "name": "Ordinary", "what": "Handle routine work.",
                     "models": [{"tool": "codex", "family": "sol", "effort": "high"}],
                     "pick": "order", "fallback": "ask"},
                    {"id": "secretary", "name": "Secretary", "what": "Coordinate the assignment.",
                     "models": [{"tool": "lead"}], "pick": "order", "fallback": "lead", "guide": SECRETARY_GUIDE},
                ],
            },
        }
        write_json(self.config_path, self.config)

    def tearDown(self):
        calls = list(self.records.calls())
        for _, task in calls:
            engine.cancel(self.records, task["call_id"])
        deadline = time.monotonic() + 10
        while any(platform.running(read_json(path / "handle.json")) for path, _ in calls) and time.monotonic() < deadline:
            time.sleep(.01)
        cleanup_temporary(self.temporary, deadline)

    def dispatch(self, *args):
        return cli.dispatch(cli.parse_args(list(args)), self.records)

    def run_role(self, role="ordinary", *extra):
        return self.dispatch("run", "--role", role, "--background", "--no-parent", "--cwd", str(self.root), *extra, "role assignment")

    def assert_no_call(self):
        self.assertEqual(list(self.records.calls()), [])
        self.assertFalse(self.trace.exists())

    def add_role(self, role_id, name, **overrides):
        roles = self.config["dispatch"]["roles"]
        role = {**roles[0], "id": role_id, "name": name, **overrides}
        roles.append(role)
        write_json(self.config_path, self.config)
        return role

    def native_prompts(self):
        events = [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]
        return ["\n".join(item["text"] for item in event["params"]["input"] if item["type"] == "text")
                for event in events if event.get("method") == "turn/start"]

    def test_role_lookup_returns_the_mechanism_without_querying_providers(self):
        self.add_role("deputy", "副手", guide=DEPUTY_GUIDE)
        self.add_role("lead", "主智能体")
        self.add_role("custom", "Custom")
        with patch("autoswarm.dispatch_inputs.read") as read:
            for lookup in ("deputy", "副手", "独立评审"):
                with self.subTest(lookup=lookup):
                    role = self.dispatch("roles", "--role", lookup)
                    self.assertEqual((role["id"], role["name"]), ("deputy", "副手"))
                    self.assertEqual(role["instructions"], DEPUTY_GUIDE)
            lead = self.dispatch("roles", "--role", "lead")
            self.assertEqual(lead["instructions"], self.dispatch("roles")["instructions"])
            secretary = self.dispatch("roles", "--role", "secretary")
            self.assertEqual(secretary["instructions"], SECRETARY_GUIDE)
            self.assertNotIn("coordination", secretary)
            self.assertNotIn("dispatch_advice", secretary)
            custom = self.dispatch("roles", "--role", "custom")
            self.assertFalse(custom.get("instructions"))
        read.assert_not_called()
        self.assert_no_call()

    def test_deputy_receives_own_mechanism_once_and_resume_keeps_role(self):
        deputy = self.add_role("deputy", "副手", guide=DEPUTY_GUIDE)
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            call = self.run_role("deputy")
        call_id = call["call_id"]
        first, = self.dispatch("wait", call_id, "--call-events-only")
        self.assertEqual(first["outcome"], "completed", first)
        self.assertEqual(self.dispatch("inspect", call_id)["role"], "deputy")
        continued = "Check the remaining objection."
        resumed = self.dispatch("resume", call_id, "--no-parent", continued)
        self.assertEqual(resumed["outcome"], "completed", resumed)
        self.assertEqual(resumed["native_session_id"], first["native_session_id"])
        self.assertEqual(self.dispatch("inspect", resumed["call_id"])["role"], "deputy")

        prompt, follow_up = self.native_prompts()
        self.assertIn("role assignment", prompt)
        self.assertEqual(prompt.count(DEPUTY_GUIDE), 1)
        self.assertEqual(re.findall(r"(?m)^## (\w+) ", prompt), ["deputy"])
        self.assertNotIn(deputy["what"], prompt)
        self.assertNotIn(self.config["dispatch"]["ask_first"], prompt)
        self.assertEqual(follow_up, continued)

    def test_ordinary_gets_own_section_and_custom_keeps_task_text(self):
        self.add_role("custom", "Custom")
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            for role in ("ordinary", "custom"):
                call = self.run_role(role)
                result, = self.dispatch("wait", call["call_id"], "--call-events-only")
                self.assertEqual(result["outcome"], "completed", result)
        ordinary, custom = self.native_prompts()
        self.assertIn(guide_section("ordinary"), ordinary)
        self.assertIn("role assignment", ordinary)
        self.assertEqual(re.findall(r"(?m)^## (\w+) ", ordinary), ["ordinary"])
        self.assertNotIn(self.config["dispatch"]["roles"][0]["what"], ordinary)
        self.assertEqual(custom, "role assignment")

    def test_custom_role_guide_reaches_its_first_native_prompt(self):
        guide = "# Data validation\n\nCheck the input before accepting the result."
        self.add_role("custom", "Validate data", guide=guide)
        self.assertEqual(self.dispatch("roles", "--role", "Validate data")["instructions"], guide)
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            call = self.run_role("Validate data")
        result, = self.dispatch("wait", call["call_id"], "--call-events-only")
        self.assertEqual(result["outcome"], "completed", result)
        self.assertEqual(self.dispatch("inspect", call["call_id"])["role"], "custom")
        prompt, = self.native_prompts()
        self.assertIn(guide, prompt)
        self.assertIn("role assignment", prompt)
        self.assertNotIn(guide_section("ordinary"), prompt)

    def test_disabled_role_is_hidden_and_refuses_preview_or_run_before_probing(self):
        ordinary = self.config["dispatch"]["roles"][0]
        ordinary.update(enabled=False, fallback="lead", what="Disabled role criterion")
        write_json(self.config_path, self.config)
        with patch("autoswarm.dispatch_inputs.read") as read:
            roles = self.dispatch("roles")
            self.assertEqual([role["id"] for role in roles["roles"]], ["secretary"])
            self.assertNotIn(ordinary["what"], roles["instructions"])
            summary = self.dispatch("roles", "--summary")
            self.assertEqual([role["id"] for role in summary["roles"]], ["secretary"])
            for lookup in ("ordinary", ordinary["name"], "普通任务", "常规任务"):
                for args in (("roles", "--role", lookup), ("preview", "--role", lookup),
                             ("run", "--role", lookup, "--cwd", str(self.root), "work")):
                    with self.subTest(args=args), self.assertRaises(SwarmError) as denied:
                        self.dispatch(*args)
                    self.assertEqual(denied.exception.code, "role_disabled")
            read.assert_not_called()
        self.assert_no_call()
        ordinary["enabled"] = True
        write_json(self.config_path, self.config)
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            self.assertEqual(self.dispatch("preview", "--role", "常规任务")["decision"], "external")

    def test_same_host_returns_role_mechanism_without_dispatch(self):
        with patch("autoswarm.dispatch_inputs.read") as read:
            preview = self.dispatch("preview", "--role", "secretary")
            choice = self.run_role("secretary")
        read.assert_not_called()
        self.assertEqual(choice["decision"], "lead")
        self.assertNotIn("coordination", preview)
        self.assertNotIn("dispatch_advice", preview)
        self.assertNotIn("instructions", preview)
        guide = choice.pop("instructions").strip()
        self.assertEqual(choice, preview)
        self.assertEqual(guide, SECRETARY_GUIDE)
        self.assertNotIn(self.config["dispatch"]["roles"][1]["what"], guide)
        self.assertNotIn("call_id", choice)
        self.assert_no_call()

    def test_external_secretary_receives_coordination_in_guide_only_once(self):
        secretary = self.config["dispatch"]["roles"][1]
        secretary["models"] = self.config["dispatch"]["roles"][0]["models"]
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:
                    secretary.update(guide="Track assigned work.", coordination={"prefer_group_dispatch": True})
                write_json(self.config_path, self.config)
                guide = self.dispatch("roles", "--role", "secretary")["instructions"].strip()
                with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
                    call = self.run_role("secretary")
                result, = self.dispatch("wait", call["call_id"], "--call-events-only")
                self.assertEqual(result["outcome"], "completed", result)
                prompt = self.native_prompts()[-1]
                self.assertIn(secretary["guide"], guide)
                self.assertEqual(prompt.count(guide), 1)
                self.assertEqual(prompt.count("同一工具"), 0 if legacy else 1)
                self.assertEqual(sum("整组" in line for line in prompt.splitlines()), 1)
                self.assertNotIn("[AutoSwarm dispatch preferences]", prompt)
                self.assertNotIn(secretary["what"], prompt)

    def test_roles_renders_current_selection_in_lead_guide_without_querying_providers(self):
        settings = self.config["dispatch"]
        self.add_role("lead", "主智能体", what="Direct the assignment.", models=[{"tool": "lead"}])
        self.add_role("custom", "Custom", what="Verify deployment metadata.")
        with patch("autoswarm.dispatch_inputs.read") as read:
            report = self.dispatch("roles")
            guide = report["instructions"]
            self.assertEqual(re.findall(r"(?m)^## (\w+) ", guide), ["lead"])
            selection = guide.split("### 选择职责", 1)[1].split("### ", 1)[0]
            for role in settings["roles"]:
                with self.subTest(role=role["id"]):
                    self.assertIn(role["id"], selection)
                    self.assertIn(role["name"], selection)
                    self.assertIn(role["what"], selection)
                    self.assertEqual(guide.count(role["what"]), 1)
            self.assertNotIn("<!-- role-selection -->", guide)
            self.assertNotIn("同一工具", guide)
            self.assertNotIn("整组", guide)
            self.assertEqual(report["ask_first"], settings["ask_first"])
            self.assertEqual(report["roles"], [{key: role[key] for key in ("id", "name")}
                                              for role in settings["roles"]])

            previous = settings["roles"][0]["what"]
            updated = "Review a routine change and verify the outcome."
            settings["roles"][0]["what"] = updated
            write_json(self.config_path, self.config)
            revised = self.dispatch("roles")
            self.assertEqual(revised, {**report, "instructions": guide.replace(previous, updated)})
            self.assertNotIn(previous, revised["instructions"])
            self.assertEqual(revised["instructions"].count(updated), 1)
            self.assertEqual(self.dispatch("roles", "--role", "lead")["instructions"], revised["instructions"])
            same_host = self.run_role("lead")
            self.assertEqual(same_host["decision"], "lead")
            self.assertEqual(same_host["instructions"], revised["instructions"])
            summary = self.dispatch("roles", "--summary")
            read.assert_not_called()
        self.assertEqual(summary["roles"], [{key: role[key] for key in ("id", "name", "what")}
                                           for role in settings["roles"]])
        self.assertNotIn("instructions", summary)
        self.assert_no_call()

    def test_roles_with_no_dispatch_config_stays_empty(self):
        write_json(self.config_path, {"providers": self.config["providers"]})
        with patch("autoswarm.dispatch_inputs.read") as read:
            self.assertEqual(self.dispatch("roles"), {"roles": [], "ask_first": ""})
        read.assert_not_called()
        self.assert_no_call()

    def test_installed_skill_launcher_reads_only_requested_role_guide(self):
        roles = self.config["dispatch"]["roles"]
        roles[:] = [roles[1], {"id": "mechanical", "name": "机械工作", "what": "Apply fixed transformations.",
                              "models": [{"tool": "lead"}]}]
        write_json(self.config_path, self.config)
        skill = self.dispatch("setup", "--host", "codex", "--skill-dir", str(self.root / "installed skill"), "--no-agents")
        installed = Path(skill["skill"])
        guides = installed / "references/roles"
        builtins = {"lead", "ordinary", "frontend", "mechanical"}
        runtime_guides = installed / "scripts/runtime/autoswarm/assets/references/roles"
        for directory in (guides, runtime_guides):
            self.assertEqual({path.stem for path in directory.glob("*.md")}, builtins)
        for role in builtins:
            guide = (guides / f"{role}.md").read_text(encoding="utf-8").strip()
            self.assertEqual(guide, guide_section(role))
            self.assertEqual(re.findall(r"(?m)^## (\w+) ", guide), [role])
        (guides / "mechanical.md").unlink()
        (runtime_guides / "mechanical.md").unlink()

        python, *launcher = skill["launcher"]
        # Isolated Python imports the installed runtime without the checkout's PYTHONPATH.
        def installed_guide(*args):
            run = subprocess.run([python, "-I", *launcher, "roles", *args], cwd=self.root,
                                 capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
            return json.loads(run.stdout)["data"]["instructions"].strip()

        lead = installed_guide()
        self.assertIn(roles[1]["what"], lead)
        previous = roles[0]["what"]
        updated = "Track dependent assignments."
        self.assertEqual(lead.count(previous), 1)
        self.assertNotIn("<!-- role-selection -->", lead)
        roles[0]["what"] = updated
        write_json(self.config_path, self.config)
        revised = installed_guide()
        self.assertEqual(revised, lead.replace(previous, updated))
        self.assertNotIn(previous, revised)
        self.assertEqual(revised.count(updated), 1)
        self.assertEqual(installed_guide("--role", "secretary"), SECRETARY_GUIDE)
        self.assert_no_call()

    def test_lead_and_desk_assistant_handoff_deliver_rules_only_to_the_main(self):
        from autoswarm.desk import control
        self.config["dispatch"]["roles"][0]["id"] = "lead"
        write_json(self.config_path, self.config)
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            expected = self.dispatch("roles")["instructions"].strip()
            result = self.dispatch("run", "--role", "lead", "--no-parent", "--cwd", str(self.root), "main task")
            controller = control.initialize(self.records)["controller_id"]
            assistant = control.assistant(self.records, controller, "coordinate", provider="codex", workspace=str(self.root))
            engine.wait(self.records, [assistant["call_id"]])
            main = self.dispatch("--controller", assistant["agent_id"], "run", "--agent", "codex",
                                 "--name", control.ASSISTANT_NAME, "--background", "--no-parent", "--cwd", str(self.root), "new main")
            content = engine.wait(self.records, [main["call_id"]])[0]["content"]
            for prompt in (result["content"], content):
                self.assertIn(expected, prompt)
                self.assertEqual(re.findall(r"(?m)^## (\w+) ", prompt), ["lead"])
                self.assertIn(self.config["dispatch"]["ask_first"], prompt)
            # A main using the same display name as Desk's assistant is still a main.
            worker = self.dispatch("--controller", main["agent_id"], "run", "--agent", "codex",
                                   "--no-parent", "--cwd", str(self.root), "verify")
            self.assertNotIn("[AutoSwarm lead]", worker["content"])

    def test_role_dispatch_passes_native_selection_and_returns_result(self):
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            roles = self.dispatch("roles")["roles"]
            self.assertEqual([role["id"] for role in roles], ["ordinary", "secretary"])
            original = self.dispatch("preview", "--role", "ordinary")
            self.assertEqual(self.dispatch("preview", "--role", "普通任务"), original)
            self.assertEqual(self.dispatch("preview", "--role", "常规任务"), original)
            call = self.run_role("常规任务")
        expected = {"model": "gpt-6.2-sol", "effort": "high"}
        self.assertEqual(call["provider"], "codex")
        self.assertEqual(call["requested_selection"], expected)
        call_id = call["call_id"]
        result, = self.dispatch("wait", call_id, "--call-events-only")
        self.assertEqual(result["outcome"], "completed", result)
        self.assertIn("role assignment", result["content"])
        self.assertNotIn("[AutoSwarm lead]", result["content"])
        self.assertEqual(self.dispatch("inspect", call_id)["role"], "ordinary")
        self.assertEqual([task["call_id"] for _, task in self.records.calls()], [call_id])
        events = [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]
        turn, = [event["params"] for event in events if event.get("method") == "turn/start"]
        self.assertEqual({key: turn[key] for key in expected}, expected)

    def test_run_rechecks_quota_after_preview_and_exhaustion_leaves_no_call(self):
        with patch("autoswarm.dispatch_inputs.read", side_effect=[snapshot(53), snapshot(0)]) as read:
            preview = self.dispatch("preview", "--role", "ordinary")
            self.assertEqual(preview["decision"], "external")
            self.assertEqual(preview["candidates"][0]["model"], "gpt-6.2-sol")
            self.assertNotIn("call_id", preview)
            self.assert_no_call()
            result = self.run_role()
        self.assertEqual(read.call_count, 2)
        self.assertEqual(result["decision"], "ask")
        self.assertNotIn("call_id", result)
        self.assert_no_call()

    def test_lead_and_metered_choices_do_not_start_a_call(self):
        self.config["dispatch"]["tools"]["codex"]["billing"] = "metered"
        write_json(self.config_path, self.config)
        with patch("autoswarm.dispatch_inputs.read", return_value=snapshot(53)):
            for role, decision in (("secretary", "lead"), ("ordinary", "ask")):
                with self.subTest(role=role):
                    for result in (self.dispatch("preview", "--role", role), self.run_role(role)):
                        self.assertEqual(result["decision"], decision)
                        self.assertNotIn("call_id", result)
                    self.assert_no_call()

    def test_conflicting_selection_flags_are_rejected_before_start(self):
        with patch("autoswarm.dispatch_inputs.read") as read:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as rejected:
                self.run_role("ordinary", "--agent", "codex")
            self.assertEqual(rejected.exception.code, 2)
            for flag, value in (("--model", "other"), ("--effort", "xhigh"), ("--provider-arg", "selection-catalog")):
                with self.subTest(flag=flag):
                    with self.assertRaises(SwarmError) as rejected:
                        self.run_role("ordinary", flag, value)
                    self.assertEqual(rejected.exception.code, "invalid_selection")
        read.assert_not_called()
        self.assert_no_call()
