"""A shared CLI for people, skills, detached runners and host hooks."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__, engine, approvals, messages
from .hosts import deliver, detect_parent
from .providers import BINARIES, discover
from .records import Records, SwarmError, read_json, write_json


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="autoswarm", description="Use your installed coding agents together from one conversation.")
    root.add_argument("--version", action="version", version=f"AutoSwarm {__version__}")
    root.add_argument("--home", help="Records/config directory (or AUTOSWARM_HOME)")
    root.add_argument("--controller", help="Retained controller_id for hosts without a native session identity")
    commands = root.add_subparsers(dest="command")
    from .desk import cli as desk_cli
    desk_cli.register(commands)
    item = commands.add_parser("roles", help="Read lead instructions, confirmation rules and the role index offline")
    view = item.add_mutually_exclusive_group()
    view.add_argument("--summary", action="store_true", help="List the selection criteria used by the lead without querying providers")
    view.add_argument("--role", help="Read one role's working instructions by ID or name without querying providers")
    commands.add_parser("preview", help="Check a role without sending a prompt").add_argument("--role", required=True)
    item = commands.add_parser("lead-transfer", help="Check the lead's quota and alternatives, or transfer with a brief")
    item.add_argument("--from-pool", choices=("codex", "claude", "gemini", "3p"), help="Current subscription pool if the host cannot identify it")
    item.add_argument("--cwd", "-C")
    item.add_argument("--input", help="Start a new lead with a UTF-8 handoff brief, or - for stdin. Omit to preview")
    item.add_argument("--confirmed", metavar="CHOICE", help="The confirmation_choice approved by the user for this transfer")
    item.set_defaults(prompt=None)
    item = commands.add_parser("handoff", help="Preview a quota checkpoint or continue it in a new background call")
    item.add_argument("call_id")
    item.add_argument("--agent", help="Send the original assignment and progress to this provider in the same workspace")
    item.add_argument("--model")
    item.add_argument("--effort")
    override = item.add_mutually_exclusive_group()
    override.add_argument("--allow-metered", action="store_true", help="User approved this named metered replacement")
    override.add_argument("--allow-unknown", action="store_true", help="User approved unknown quota for this named replacement")
    for name in ("agents", "doctor"):
        item = commands.add_parser(name)
        item.add_argument("--json", action="store_true", help="JSON is also the default")
        if name == "doctor":
            item.add_argument("--agent", action="append", help="Provider to check; repeat to select several")
            item.add_argument("--probe", action="store_true", help="Spend model calls to verify invocation and native resume")
            item.add_argument("--cwd", default=os.getcwd(), help="Native project/config context for the probe")
    for name in ("run", "resume"):
        item = commands.add_parser(name)
        if name == "run":
            target = item.add_mutually_exclusive_group(required=True)
            target.add_argument("--agent")
            target.add_argument("--role", help="Choose an available model from a configured role")
            item.add_argument("--no-auto-handoff", action="store_true", help="Keep the checkpoint for manual review if this role runs out of quota")
            override = item.add_mutually_exclusive_group()
            override.add_argument("--allow-metered", action="store_true", help="Explicitly approved metered --agent and --model")
            override.add_argument("--allow-unknown", action="store_true", help="Explicitly approved unknown quota for --agent and --model")
            item.add_argument("--cwd", "--directory", "-C", default=os.getcwd())
            item.add_argument("--name", help="Conversation name, unique under this assigning parent")
            item.add_argument("--allow-peer", action="append", default=None, help="Parent-authorized peer name/agent ID; repeat to allow several")
            item.add_argument("--communication-rules", help="Concise communication instructions from the assigning parent")
        else:
            item.add_argument("call_id")
        item.add_argument("prompt", nargs="?")
        item.add_argument("--input", help="UTF-8 prompt file; '-' reads stdin")
        item.add_argument("--background", action="store_true")
        item.add_argument("--notify-parent", action="store_true", help="Opt into callbacks through the original host binding; background execution alone uses wait/receive")
        item.add_argument("--model", help="Native model ID for this child; omitted preserves native defaults")
        item.add_argument("--effort", help="Native reasoning effort/variant for this child; omitted preserves native defaults")
        item.add_argument("--provider-arg", action="append", default=None, help="Native argument; use --provider-arg=--flag")
        item.add_argument("--delegate-approvals", choices=["on", "off"], help="Override parent approval delegation for this child (default: config, on)")
        group = item.add_mutually_exclusive_group()
        group.add_argument("--parent", help="JSON binding to the original host session")
        group.add_argument("--no-parent", action="store_true")
    for name in ("wait", "receive"):
        item = commands.add_parser(name)
        item.add_argument("call_ids", nargs="*")
        item.add_argument("--message", help="Wait for or receive a reply to this message")
        if name == "wait":
            item.add_argument("--any", action="store_true", dest="any_result")
            item.add_argument("--peek", action="store_true", help="Read without acknowledging receipt; used by native host integrations")
            item.add_argument("--unseen", action="store_true", help="Wait for a native request not yet delivered, or the final result")
            item.add_argument("--call-events-only", action="store_true", help=argparse.SUPPRESS)
    for name in ("send", "reply"):
        item = commands.add_parser(name)
        item.add_argument("target", help="Peer name, agent ID or parent; reply takes a message ID")
        item.add_argument("prompt", nargs="?")
        item.add_argument("--input", help="UTF-8 message file; '-' reads stdin")
        if name == "send":
            item.add_argument("--interrupt", action="store_true", help="Request priority handling; use native live input first, otherwise interrupt the running turn")
    for name in ("cancel", "inspect", "deliver"):
        item = commands.add_parser(name)
        item.add_argument("call_id")
        if name == "deliver":
            item.add_argument("--request", help="Redeliver a pending native request instead of the final result")
    item = commands.add_parser("models", help="Models and reasoning efforts the agent reports itself (no model call)")
    item.add_argument("--agent", required=True)
    item = commands.add_parser("config")
    item.add_argument("--import-dispatch", metavar="PATH", help="Copy role, tool and quota settings into this AutoSwarm home")
    item.add_argument("--delegate-approvals", choices=["on", "off"], help="Persist the default parent delegation setting; enabled by default")
    item.add_argument("--capture-events", choices=["on", "off", "auto"], help="Keep native process events for Desk: on, off (default), or auto = only agents whose own session records Desk cannot read")
    item.add_argument("--event-max-call-mb", type=float, help="Stop capturing one call's events above this size (default 64; 0 = no limit)")
    item = commands.add_parser("approvals")
    item.add_argument("call_id", nargs="?")
    for name in ("approve", "deny"):
        item = commands.add_parser(name)
        item.add_argument("call_id")
        item.add_argument("request_id")
        item.add_argument("--by", choices=["parent", "user"], default="parent", dest="actor", help="user relays an explicit human decision; it is not permission to impersonate one")
        item.add_argument("--scope", choices=["once", "session"], default="once", help="Native grant scope, when supported")
        item.add_argument("--message", default="")
    item = commands.add_parser("answer", help="Answer a child's native question, confirmation or form")
    item.add_argument("call_id")
    item.add_argument("request_id")
    item.add_argument("prompt", nargs="?", help="Native response JSON; --input avoids shell quoting")
    item.add_argument("--input", help="UTF-8 JSON response file; '-' reads stdin")
    item.add_argument("--by", choices=["parent", "user"], default="parent", dest="actor")
    item = commands.add_parser("calls")
    item.add_argument("--pending-return", action="store_true")
    item.add_argument("--host")
    item.add_argument("--parent-workspace")
    item.add_argument("--parent-session")
    item.add_argument("--parent-instance")
    item = commands.add_parser("bind")
    item.add_argument("--host", choices=["codex", "claude-code", "opencode", "command"], required=True)
    item.add_argument("--session", required=True)
    item.add_argument("--endpoint")
    item.add_argument("--mode", choices=["native", "hook"], default="native")
    item.add_argument("--output", required=True)
    item.add_argument("--bridge-argv", help="JSON argv array for a custom bridge")
    item.add_argument("--token-env")
    item.add_argument("--workspace")
    item = commands.add_parser("setup")
    item.add_argument("--host", choices=list(BINARIES), required=True)
    item.add_argument("--skill-dir")
    item.add_argument("--settings-file", help="Claude settings.json; merged with existing settings")
    item.add_argument("--plugin-dir", help="OpenCode plugin destination")
    item.add_argument("--no-agents", action="store_true", help="Skip the agent discovery in the result")
    item = commands.add_parser("skills", help="Read whether each host can see an installed AutoSwarm Skill")
    item.add_argument("--host", action="append", help="Host to check; repeat to select several")
    item.add_argument("--verify", action="store_true", help="Also start each installed launcher once (no model calls)")
    item.add_argument("--refresh", action="store_true", help="Update outdated skill copies of AutoSwarm (code, references, text), keeping their launcher argv")
    item = commands.add_parser("hook")
    item.add_argument("--host", choices=["claude-code"], required=True)
    item.add_argument("--event", choices=["session-start", "post-tool", "stop"], required=True)
    commands.add_parser("_runner", help=argparse.SUPPRESS).add_argument("call_id")
    commands.add_parser("_message", help=argparse.SUPPRESS).add_argument("message_id")
    item = commands.add_parser("_receipt", help=argparse.SUPPRESS)
    item.add_argument("call_id")
    item.add_argument("--session", required=True)
    item.add_argument("--message", required=True)
    item.add_argument("--request")
    item.add_argument("--issue", help=argparse.SUPPRESS)
    return root


def prompt_from(args) -> str:
    if args.input and args.prompt is not None:
        raise SwarmError("invalid_input", "Use a prompt or --input, not both")
    if args.input and args.input != "-":
        value = Path(args.input).read_text(encoding="utf-8")
    elif args.input == "-" or (args.prompt is None and not sys.stdin.isatty()):
        value = sys.stdin.read()
    else:
        value = args.prompt or ""
    if not value.strip():
        raise SwarmError("invalid_input", "Provide a prompt or --input file")
    return value


def dispatch(args, records: Records):
    name = args.command
    if name in {"roles", "preview"}:
        from .dispatch import preview, role_guide, summaries
        config = records.config()
        if name == "roles":
            if args.summary:
                return summaries(config)
            if args.role is not None:
                return role_guide(config, args.role)
        return preview(config, args.role)
    if name == "lead-transfer":
        from .lead_transfer import transfer
        return transfer(records, controller=args.controller, from_pool=args.from_pool, cwd=args.cwd,
                        brief=prompt_from(args) if args.input is not None else None, confirmed=args.confirmed)
    if name == "handoff":
        from .handoff import handoff
        return handoff(records, args.call_id, controller=args.controller, agent=args.agent, model=args.model,
                       effort=args.effort, allow_metered=args.allow_metered, allow_unknown=args.allow_unknown)
    if name == "desk":
        from .desk import cli as desk_cli
        return desk_cli.dispatch(args, records, prompt_from)
    if name in {"agents", "doctor"}:
        value = {"agents": discover(records.config(), args.agent if name == "doctor" else None), "home": str(records.home)}
        if name == "doctor":
            if args.probe:
                if not args.agent:
                    raise SwarmError("invalid_input", "Select the providers to test with --agent; --probe spends model calls")
                from .doctor import probe
                value["probes"] = [probe(records, agent["provider"], args.cwd) for agent in value["agents"]]
                value["verified"] = bool(value["probes"]) and all(result["verified"] for result in value["probes"])
                for agent, result in zip(value["agents"], value["probes"]):
                    agent["invocation_verified"] = result["verified"]
            value["parent"] = detect_parent()
            value["note"] = "Executable checks do not spend model calls or prove authentication. Native return requires a host binding or installed lifecycle integration."
        return value
    if name in {"run", "resume"}:
        prompt = prompt_from(args)
        parent = engine.parent_from_options(args.parent, args.no_parent)
        callback_parent = parent
        if name == "resume" and parent is None and not args.no_parent:
            callback_parent = records.require(args.call_id)[1].get("parent")
        if args.notify_parent and not args.background:
            raise SwarmError("invalid_input", "Use --notify-parent with --background, or collect the foreground result directly")
        if args.notify_parent and (not callback_parent or (callback_parent.get("mode") != "hook" and not callback_parent.get("endpoint") and callback_parent.get("host") != "command")):
            raise SwarmError("parent_endpoint_required", "--notify-parent needs a usable original host binding. Omit it and collect results with wait/receive.")
        common = {"parent": parent, "model": args.model, "effort": args.effort, "provider_args": args.provider_arg, "return_mode": "native" if args.notify_parent else "wait", "delegate_approvals": None if args.delegate_approvals is None else args.delegate_approvals == "on"}
        if name == "run":
            from .dispatch import instructions, preview
            config = records.config()
            agent, role = args.agent, None
            if args.role is not None:
                if any(value is not None for value in (args.model, args.effort, args.provider_arg)) or args.allow_metered or args.allow_unknown:
                    raise SwarmError("invalid_selection", "Role selection cannot be combined with provider or billing overrides")
                choice = preview(config, args.role)
                if choice["decision"] == "lead":
                    # An in-host worker has no AutoSwarm runner to supply its instructions.
                    return {**choice, "instructions": instructions(choice["id"], config["dispatch"])}
                if choice["decision"] != "external":
                    return choice
                selected = choice["candidates"][0]
                agent, role = selected["provider"], choice["id"]
                common.update(model=selected["model"], effort=selected["effort"])
            info = engine.start_call(records, agent, prompt, args.cwd, controller=args.controller,
                                     name=args.name, peers=args.allow_peer, rules=args.communication_rules,
                                     role=role, run_config=config, auto_handoff=not args.no_auto_handoff,
                                     allow_metered=args.allow_metered,
                                     allow_unknown=args.allow_unknown, **common)
        else:
            info = engine.resume(records, args.call_id, prompt, inherit_parent=not args.no_parent, **common)
        if args.background:
            return info
        from .handoff import collect
        values = collect(records, [info["call_id"]], controller=info["controller_id"])
        return values[0] if len(values) == 1 else values
    if name in {"send", "reply"}:
        sender = messages.identity(records, args.controller)
        text = prompt_from(args)
        return messages.send(records, args.target, text, sender=sender, interrupt=args.interrupt) if name == "send" else messages.reply(records, args.target, text, sender=sender)
    if name in {"wait", "receive"} and args.message:
        if args.call_ids:
            raise SwarmError("invalid_input", "Select call IDs or --message")
        return messages.wait(records, args.message, sender=messages.identity(records, args.controller), block=name == "wait", mark=not getattr(args, "peek", False))
    if name == "wait":
        if not args.peek and not args.call_events_only and args.call_ids:
            from .handoff import collect
            return collect(records, args.call_ids, controller=args.controller, any_result=args.any_result, unseen=args.unseen)
        return engine.wait(records, args.call_ids, any_result=args.any_result, mark_received=not args.peek, unseen=args.unseen, controller=args.controller, include_inbox=not args.call_events_only)
    if name == "receive":
        return engine.receive(records, args.call_ids, controller=args.controller)
    if name == "inspect":
        if args.call_id.startswith("msg_"):
            return messages.inspect(records, args.call_id)
        return engine.inspect_call(records, args.call_id)
    if name == "cancel":
        return engine.cancel(records, args.call_id)
    if name == "deliver":
        if args.call_id.startswith("msg_"):
            return messages.retry(records, args.call_id, sender=messages.identity(records, args.controller))
        return deliver(records, args.call_id, explicit=True, request_id=args.request)
    if name == "models":
        from .models import catalog
        return catalog(records.config(), args.agent)
    if name == "config":
        if args.import_dispatch is not None:
            from .dispatch import import_settings
            if any(value is not None for value in (args.capture_events, args.delegate_approvals, args.event_max_call_mb)):
                raise SwarmError("invalid_input", "Import dispatch settings separately from other config changes")
            return import_settings(records, args.import_dispatch)
        from . import capture
        events = capture.configure(records, capture={"on": True, "off": False, "auto": "auto", None: None}[args.capture_events], max_call_mb=args.event_max_call_mb)
        result = approvals.configure(records, None if args.delegate_approvals is None else args.delegate_approvals == "on")
        if args.capture_events is not None or args.event_max_call_mb is not None:
            result["events"] = events
        return result
    if name == "_message":
        return messages.deliver_to_host(records, args.message_id)
    if name == "approvals":
        ids = [args.call_id] if args.call_id else [task["call_id"] for _, task in records.calls(skip_unreadable=True)]
        return [request for call_id in ids for request in approvals.pending(records, call_id)]
    if name == "answer":
        try:
            response = json.loads(prompt_from(args))
        except ValueError as error:
            raise SwarmError("invalid_answer", "Answer must be valid JSON: " + str(error)) from error
        return approvals.answer(records, args.call_id, args.request_id, response, actor=args.actor)
    if name in {"approve", "deny"}:
        return approvals.decide(records, args.call_id, args.request_id, "allow" if name == "approve" else "deny", actor=args.actor, scope=args.scope, message=args.message)
    if name == "_receipt":
        from .records import now
        from .platform import session_lease
        directory, task = records.require(args.call_id)
        parent = task.get("parent") or {}
        if parent.get("host") != "opencode" or parent.get("session_id") != args.session:
            raise SwarmError("parent_mismatch", "Native receipt does not match this call's original parent")
        if args.request:
            directory = approvals.location(records, args.call_id, args.request)
        if args.issue:
            value = {"diagnostic_at": args.issue, "at": now()}
            write_json(directory / "communication-received.json", value)
            return value
        lease = session_lease(directory / "delivery.lock")
        try:
            value = {"state": "delivered", "continued": True, "mechanism": "opencode_plugin", "message_id": args.message, "call_id": args.call_id, "at": now()}
            if args.request:
                value["request_id"] = args.request
            write_json(directory / "delivery.json", value)
            return value
        finally:
            lease.close()
    if name == "calls":
        values = []
        for directory, task in records.calls(skip_unreadable=True):
            parent = task.get("parent") or {}
            if args.host and parent.get("host") != args.host:
                continue
            if args.parent_workspace and parent.get("workspace") != args.parent_workspace:
                continue
            if args.parent_session and parent.get("session_id") != args.parent_session:
                continue
            if args.parent_instance and parent.get("host_instance") != args.parent_instance:
                continue
            if args.pending_return and (not parent or task.get("return_mode") == "wait" or (directory / "received.json").exists() or read_json(directory / "delivery.json", {}).get("state") == "delivered"):
                continue
            values.append(engine.inspect_call(records, task["call_id"]))
        return values
    if name == "bind":
        parent = {"host": args.host, "session_id": args.session, "mode": args.mode}
        for field in ("endpoint", "token_env", "workspace"):
            if getattr(args, field):
                parent[field] = getattr(args, field)
        if args.bridge_argv:
            parent["command"] = json.loads(args.bridge_argv)
        if args.host in {"codex", "opencode"} and args.mode == "native" and not args.endpoint:
            raise SwarmError("parent_endpoint_required", "Bind the original host endpoint; do not start a separate replacement host")
        write_json(Path(args.output).expanduser(), parent)
        return {"parent": parent, "file": str(Path(args.output).expanduser().resolve())}
    if name == "setup":
        from .setup import install
        return install(records, args.host, args.skill_dir, args.settings_file, args.plugin_dir, discover_agents=not args.no_agents)
    if name == "skills":
        from .skills import refresh, status
        if args.refresh:
            for host in args.host or []:
                refresh(records, host)
        return status(records, args.host, verify=args.verify)
    raise SwarmError("unknown_command", str(name))


def desk_prompts():
    from .desk.cli import PROMPT_COMMANDS
    return PROMPT_COMMANDS


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    root = parser()
    args, remaining = root.parse_known_args(argv)
    # Python 3.10 argparse can leave an optional trailing positional behind
    # when flags occur after the required call ID. Preserve the same CLI
    # ordering accepted by newer Python versions without accepting extra flags.
    if (args.command in {"run", "resume", "send", "reply"} or (args.command == "desk" and args.desk_command in desk_prompts())) and args.prompt is None and len(remaining) == 1 and not remaining[0].startswith("-"):
        args.prompt = remaining.pop()
    if remaining:
        root.error("unrecognized arguments: " + " ".join(remaining))
    return args


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parse_args()
    if args.command is None:
        parser().print_help()
        return
    records = Records(args.home)
    if args.command == "_runner":
        from .runner import execute
        raise SystemExit(execute(records, args.call_id))
    if args.command == "hook":
        from .hooks import handle_hook
        raise SystemExit(handle_hook(records, args.event))
    try:
        value = dispatch(args, records)
        print(json.dumps({"ok": True, "data": value, "error": None}, ensure_ascii=False))
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "error": {"code": "wait_interrupted", "message": "Waiting interrupted; background calls remain available. Use cancel to stop a call."}}), file=sys.stderr)
        raise SystemExit(130)
    except (SwarmError, OSError, ValueError) as error:
        print(json.dumps({"ok": False, "data": None, "error": {"code": getattr(error, "code", "operation_failed"), "message": str(error)}}, ensure_ascii=False))
        raise SystemExit(1)
