"""Desk's CLI installs, with an offline package manager in place of the vendors' servers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from autoswarm import platform
from autoswarm.desk import installers
from autoswarm.providers import BINARIES


# Stands in for npm: reports its arguments and environment, then works until told to stop.
NPM = """
import os, sys, time
print("fake npm", *sys.argv[1:], flush=True)
print("PYTHONPATH", os.environ.get("PYTHONPATH"), flush=True)
pid = os.environ.get("FAKE_NPM_PID")
if pid:
    with open(pid, "w") as out:
        out.write(str(os.getpid()))
    time.sleep(600)
print("安装失败" if os.environ.get("FAKE_NPM_EXIT") else "已安装", file=sys.stderr, flush=True)
sys.exit(int(os.environ.get("FAKE_NPM_EXIT", "0")))
"""


class InstallerCommandTests(unittest.TestCase):
    def test_every_supported_cli_has_a_command_for_each_system_and_a_guide(self):
        self.assertEqual(set(installers.INSTALLERS), set(BINARIES))
        for provider, entry in installers.INSTALLERS.items():
            with self.subTest(provider):
                self.assertTrue(entry["windows"] and entry["posix"])
                self.assertTrue(entry["guide"].startswith("https://"))
                self.assertNotIn("http://", entry["windows"] + entry["posix"])

    def test_a_missing_package_manager_is_replaced_or_reported(self):
        with patch.object(installers, "SYSTEM", "windows"), patch.object(installers.shutil, "which", return_value=None):
            self.assertEqual(installers.command("copilot"), "npm install -g @github/copilot")
            self.assertRegex(installers.command("nanobot"), r"^irm https://astral\.sh/uv/install\.ps1 \| iex; .*uv\.exe\" tool install nanobot-ai$")
            listed = installers.catalog()
        self.assertEqual({provider: item["needs"] for provider, item in listed.items() if item["needs"]},
                         {"copilot": "Node.js 22+", "opencode": "Node.js", "codebuddy": "Node.js 18+", "dsh": "Node.js 24+"})
        with patch.object(installers, "SYSTEM", "windows"), patch.object(installers.shutil, "which", side_effect=lambda name: name):
            self.assertTrue(installers.command("copilot").startswith("winget install --id GitHub.Copilot "))
            self.assertEqual(installers.command("nanobot"), "uv tool install nanobot-ai")
            with patch.object(installers, "_node_version", return_value=22):
                self.assertEqual([provider for provider, item in installers.catalog().items() if item["needs"]], ["dsh"])


class InstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        folder = self.root / "bin"
        folder.mkdir()
        script = self.root / "npm.py"
        script.write_text(NPM, encoding="utf-8")
        if os.name == "nt":
            (folder / "npm.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        else:
            (folder / "npm").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
            (folder / "npm").chmod(0o755)
        self.env = {**os.environ, "PATH": str(folder) + os.pathsep + os.environ["PATH"], "PYTHONIOENCODING": "utf-8",
                    "PYTHONPATH": str(Path(installers.__file__).resolve().parents[2])}

    def start(self, **env):
        return subprocess.Popen([sys.executable, "-m", "autoswarm", "--home", str(self.root / "state"), "desk", "install", "--agent", "codebuddy"],
                                env={**self.env, **env}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def finish(self, process):
        """The result once the command has ended on its own, while stdin is still open as in Desk."""
        code = process.wait(60)
        output, log = process.stdout.read(), process.stderr.read()
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()
        self.assertEqual(code, 0, log)
        return json.loads(output)["data"], log

    def test_runs_the_official_command_and_reports_its_exit_code(self):
        result, log = self.finish(self.start())
        self.assertEqual(result, {"provider": "codebuddy", "exit_code": 0, "cancelled": False})
        self.assertIn("fake npm install -g @tencent-ai/codebuddy-code", log)
        self.assertIn("PYTHONPATH None", log)
        self.assertIn("已安装", log)

        result, log = self.finish(self.start(FAKE_NPM_EXIT="3"))
        self.assertNotEqual(result["exit_code"], 0)
        self.assertFalse(result["cancelled"])
        self.assertIn("安装失败", log)

    def test_closing_stdin_stops_everything_the_command_started(self):
        mark = self.root / "pid"
        process = self.start(FAKE_NPM_PID=str(mark))
        try:
            deadline = time.monotonic() + 60
            while not (mark.exists() and mark.read_text()) and time.monotonic() < deadline:
                time.sleep(0.05)
            pid = int(mark.read_text())
            self.assertIsNotNone(platform.identity(pid))
            output, _ = process.communicate(timeout=60)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        self.assertTrue(json.loads(output)["data"]["cancelled"])
        deadline = time.monotonic() + 10
        while platform.identity(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIsNone(platform.identity(pid))
