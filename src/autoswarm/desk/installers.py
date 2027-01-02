"""Install an agent's CLI with its vendor's own command, when the user asks for it in Desk."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading

from .. import platform
from ..providers import BINARIES

SYSTEM = "windows" if os.name == "nt" else "posix"
# The commands are the vendors' own and are shown to the user as they will run.
# npm and uv packages use one command on every system; `first_run` is what signs in
# or configures the CLI, where that is not simply its own name.
INSTALLERS = {
    "codex": {
        "windows": "irm https://chatgpt.com/codex/install.ps1 | iex",
        "posix": "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
        "guide": "https://github.com/openai/codex",
    },
    "claude-code": {
        "windows": "irm https://claude.ai/install.ps1 | iex",
        "posix": "curl -fsSL https://claude.ai/install.sh | bash",
        "guide": "https://code.claude.com/docs/en/setup",
    },
    "opencode": {
        "windows": "npm install -g @opencode/cli@latest",
        "posix": "curl -fsSL https://opencode.ai/v2/install | bash",
        "guide": "https://github.com/anomalyco/opencode",
    },
    "cursor": {
        "windows": "irm 'https://cursor.com/install?win32=true' | iex",
        "posix": "curl https://cursor.com/install -fsS | bash",
        "guide": "https://cursor.com/cli",
    },
    "copilot": {
        "windows": "winget install --id GitHub.Copilot --exact --accept-package-agreements --accept-source-agreements --disable-interactivity",
        "without_winget": "npm install -g @github/copilot", "node": 22,
        "posix": "curl -fsSL https://gh.io/copilot-install | bash",
        "guide": "https://github.com/github/copilot-cli",
    },
    "muse": {
        "windows": "irm https://dev.meta.ai/install.ps1 | iex",
        "posix": "curl -fsSL https://dev.meta.ai/install.sh | sh",
        "guide": "https://dev.meta.ai/docs/muse-code",
    },
    "codebuddy": {
        "windows": "npm install -g @tencent-ai/codebuddy-code", "node": 18,
        "posix": "npm install -g @tencent-ai/codebuddy-code",
        "guide": "https://www.workbuddy.ai/docs/cli/installation",
    },
    "hermes": {
        "windows": "& ([scriptblock]::Create((irm https://hermes-agent.nousresearch.com/install.ps1))) -NonInteractive",
        "posix": "curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash -s -- --non-interactive",
        "guide": "https://github.com/NousResearch/hermes-agent", "first_run": "hermes setup",
    },
    "nanobot": {
        "windows": "uv tool install nanobot-ai",
        "posix": "uv tool install nanobot-ai",
        "guide": "https://github.com/HKUDS/nanobot", "first_run": "nanobot onboard --wizard",
    },
    "dsh": {
        # Without a tag npm finds no version: only prereleases are published.
        "windows": "npm install -g @deepseek-ai/dsh@latest", "node": 24,
        "posix": "npm install -g @deepseek-ai/dsh@latest",
        "guide": "https://github.com/deepseek-ai/deepseek-harness", "first_run": "dsh web",
    },
    "grok": {
        "windows": "irm https://x.ai/cli/install.ps1 | iex",
        "posix": "curl -fsSL https://x.ai/cli/install.sh | bash",
        "guide": "https://docs.grok.com/build/overview",
    },
    "kimi": {
        "windows": "irm https://code.kimi.com/kimi-code/install.ps1 | iex",
        "posix": "curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash",
        "guide": "https://github.com/MoonshotAI/kimi-code",
    },
    "antigravity": {
        "windows": "irm https://antigravity.google/cli/install.ps1 | iex",
        "posix": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
        "guide": "https://antigravity.google/docs/getting-started",
    },
    "jiuwen": {
        # Its package supports Python 3.11-3.13; uv fetches one when the computer has none.
        "windows": "uv tool install --python 3.13 workswarm",
        "posix": "uv tool install --python 3.13 workswarm",
        "guide": "https://github.com/openJiuwen-ai/jiuwenswarm", "first_run": "jiuwenswarm-init",
    },
}
# Without uv, its own installer runs first. It is not on PATH yet in the same shell.
UV_FIRST = {
    "windows": "irm https://astral.sh/uv/install.ps1 | iex; & \"$HOME\\.local\\bin\\uv.exe\"",
    "posix": "curl -LsSf https://astral.sh/uv/install.sh | sh && ~/.local/bin/uv",
}


def command(provider: str) -> str:
    """The command that installs this CLI on this computer, with the package managers it has."""
    entry = INSTALLERS[provider]
    value = entry[SYSTEM]
    if value.startswith("winget ") and not shutil.which("winget"):
        value = entry["without_winget"]
    if value.startswith("uv ") and not shutil.which("uv"):
        value = UV_FIRST[SYSTEM] + value.removeprefix("uv")
    return value


def _node_version() -> int:
    """The installed Node.js major version, or 0 when npm cannot be used."""
    node = shutil.which("node")
    if not node or not shutil.which("npm"):
        return 0
    found = re.match(r"v(\d+)\.", subprocess.run([node, "--version"], capture_output=True, text=True).stdout)
    return int(found.group(1)) if found else 0


def catalog() -> dict:
    """How each CLI is installed here: {provider: {command, guide, first_run, needs}}."""
    node = _node_version()
    result = {}
    for provider, entry in INSTALLERS.items():
        value = command(provider)
        needs = ""
        if value.startswith("npm ") and node < entry.get("node", 1):
            needs = f"Node.js {entry['node']}+" if "node" in entry else "Node.js"
        result[provider] = {"command": value, "guide": entry["guide"], "first_run": entry.get("first_run", BINARIES[provider]), "needs": needs}
    return result


def install(provider: str) -> dict:
    """Run the install command, with its output on stderr, until it ends or stdin closes.

    Desk closes stdin to cancel, and it also closes when Desk exits. The exit code alone does
    not show that the CLI works: Desk looks for it again in a refreshed environment.
    """
    # PowerShell 7's module path breaks Windows PowerShell's own modules, and Desk's Python
    # path would reach the installers that run Python.
    env = {key: value for key, value in os.environ.items() if key.upper() not in {"PSMODULEPATH", "PYTHONPATH"}}
    if os.name == "nt":
        # A progress bar slows Windows PowerShell's downloads down many times.
        script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'; " + command(provider)
        argv = ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]
    else:
        argv = ["bash", "-c", "set -o pipefail; " + command(provider)]
    process = subprocess.Popen(argv, env=env, cwd=Path.home(), stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=sys.stderr, **platform.detached_options())
    cancelled = threading.Event()

    def cancel_when_closed():
        # os.read: a thread waiting in sys.stdin would hold its lock while Python exits.
        while os.read(0, 1024):
            pass
        cancelled.set()
        platform.stop_child(process)

    watcher = threading.Thread(target=cancel_when_closed, daemon=True)
    watcher.start()
    code = process.wait()
    if cancelled.is_set():
        watcher.join()  # The shell can end before everything it started has been stopped.
    return {"provider": provider, "exit_code": code, "cancelled": cancelled.is_set()}
