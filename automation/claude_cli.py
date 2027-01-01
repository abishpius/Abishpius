"""Run the installed Claude Code program as a text-only model.

Calls use the documented non-interactive mode (`claude -p`) and the existing subscription sign-in.
Claude gets no tools, project files, hooks, plugins or MCP servers, runs in an empty folder, and
does not receive API keys or Git credentials from this process.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .common import LOCAL_CONFIG, STATE, ProviderError, log, read_json, run_quiet, settings, write_json

# Everything the child process may see. An allowlist keeps out API keys, which Claude Code would
# otherwise prefer over the subscription, and any other secret.
PASS_ENV = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATH", "PATHEXT", "TEMP", "TMP", "USERNAME", "USERPROFILE",
            "HOMEDRIVE", "HOMEPATH", "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "LANG",
            "CLAUDE_CONFIG_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "NODE_EXTRA_CA_CERTS"}
LIMIT = re.compile(r"hit your .{0,30}limit|usage limit|limit reached|out of .{0,20}(usage|credits)", re.I)
AUTH = re.compile(r"not logged in|/login|login expired|failed to authenticate|oauth", re.I)
SIGN_IN = "Open a terminal, run `claude`, and sign in with your Claude subscription."


@dataclass
class Reply:
    text: str
    usage: dict = field(default_factory=dict)
    limits: dict = field(default_factory=dict)

    @property
    def used(self) -> str:
        windows = self.limits.get("unifiedWindows") or {}
        return ", ".join(f"{name} {w.get('utilization', 0):.0%}" for name, w in windows.items()) or "unknown"


def candidates() -> list[Path]:
    """Places to look, in order. Only real executables: .cmd wrappers would go through a shell."""
    exe, home = "claude.exe" if sys.platform == "win32" else "claude", Path.home()
    found = [home / ".local" / "bin" / exe]
    if on_path := shutil.which(exe):
        found.append(Path(on_path))
    for base, rest in (("LOCALAPPDATA", "Programs/claude"), ("LOCALAPPDATA", "Microsoft/WinGet/Links"),
                       ("APPDATA", "npm/node_modules/@anthropic-ai/claude-code/bin")):
        if os.environ.get(base):
            found.append(Path(os.environ[base]) / rest / exe)
    return found


def find() -> str:
    """Return the absolute path of Claude Code and remember it in the local config file."""
    config = read_json(LOCAL_CONFIG, {})
    saved = config.get("claude_path")
    if saved and Path(saved).is_file():
        return saved
    for path in candidates():
        if path.is_file():
            write_json(LOCAL_CONFIG, {**config, "claude_path": str(path.resolve())})
            return str(path.resolve())
    raise ProviderError("Claude Code is not installed, or was not found in the usual places", "auth")


def child_env(max_output: int | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in PASS_ENV}
    env.update(CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", DISABLE_AUTOUPDATER="1")
    if max_output:
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(max_output)
    return env


def _run(exe: str, args: list[str], text: str, timeout: float, max_output: int | None = None):
    folder = STATE / "claude-workdir"  # always empty, so there is no project to pick up
    folder.mkdir(parents=True, exist_ok=True)
    try:
        return run_quiet([exe, *args], input=text.encode("utf-8"), cwd=folder, env=child_env(max_output), timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ProviderError(f"Claude Code did not finish within {timeout:.0f} seconds") from None
    except OSError as exc:
        raise ProviderError(f"Claude Code could not be started: {exc}") from exc


def version(exe: str) -> str:
    return _run(exe, ["--version"], "", 30).stdout.decode("utf-8", "replace").strip()


def check_auth(exe: str) -> str:
    """Require a claude.ai subscription sign-in. Returns the plan. The account's email is not kept."""
    done = _run(exe, ["auth", "status"], "", 60)
    try:
        status = json.loads(done.stdout.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise ProviderError("Claude Code did not report its sign-in status", "auth") from None
    if not status.get("loggedIn"):
        raise ProviderError(f"Claude Code is not signed in. {SIGN_IN}", "auth")
    if status.get("authMethod") != "claude.ai" or status.get("apiProvider") != "firstParty" or not status.get("subscriptionType"):
        raise ProviderError(f"Claude Code is not using a Claude subscription, so calls could be billed. {SIGN_IN}", "billing")
    return status["subscriptionType"]


def require_no_extra_billing(reply: Reply) -> None:
    """Refuse to work unless Claude Code reports that usage beyond the plan is turned off."""
    state = reply.limits.get("overageStatus")
    if state != "rejected":
        why = "is turned on" if state else "could not be checked"
        raise ProviderError(f"Extra usage billing {why}, so nothing was generated. Turn usage credits off at "
                            "https://claude.ai/settings/usage", "billing")


def call(exe: str, *, model: str, effort: str, system: str, text: str, schema: dict | None, timeout: float,
         max_output: int) -> Reply:
    """One isolated request. The prompt goes through standard input, never the command line."""
    if "fable" in model:
        raise ProviderError("Fable models can bill usage credits and are not allowed here", "billing")
    args = ["-p", "--output-format", "stream-json", "--verbose", "--model", model, "--effort", effort,
            "--system-prompt", system, "--tools", "", "--safe-mode", "--setting-sources", "", "--strict-mcp-config",
            "--disable-slash-commands", "--no-session-persistence", "--permission-mode", "dontAsk"]
    if schema:
        args += ["--json-schema", json.dumps(schema, separators=(",", ":"))]
    done = _run(exe, args, text, timeout, max_output)
    return parse(done.stdout.decode("utf-8", "replace"), done.returncode, schema is not None)


def parse(output: str, returncode: int, structured: bool) -> Reply:
    """Read Claude Code's event stream: one JSON object per line, ending with a `result`."""
    result, start, limits, code = None, {}, {}, ""
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            start = event
        elif kind == "rate_limit_event":
            limits = event.get("rate_limit_info") or {}
        elif kind == "assistant":
            code = event.get("error") or code
        elif kind == "result":
            result = event

    # Safety first: these mean the isolation or billing assumptions do not hold.
    if start.get("apiKeySource", "none") != "none":
        raise ProviderError("Claude Code used an API key instead of the subscription", "billing")
    if limits.get("isUsingOverage"):
        raise ProviderError("Claude Code is billing usage beyond the plan; stopped", "billing")
    if set(start.get("tools") or []) - {"StructuredOutput"} or start.get("mcp_servers"):
        raise ProviderError("Claude Code started with tools enabled", "billing")

    message = str((result or {}).get("result") or "")[:300]
    if result is None or result.get("is_error") or returncode:
        if limits.get("status") == "rejected" or code in ("rate_limit", "billing_error") or LIMIT.search(message):
            raise ProviderError(f"Claude usage limit reached{_reset(limits)}", "limit")
        if code in ("authentication_failed", "oauth_org_not_allowed") or AUTH.search(message):
            raise ProviderError(f"Claude Code sign-in is missing or expired. {SIGN_IN}", "auth")
        if "structured_output" in str((result or {}).get("subtype")):
            raise ProviderError("Claude Code could not produce the required structure", "invalid")
        raise ProviderError(f"Claude Code failed: {code or 'no result'} (exit code {returncode}). {message}".strip())
    if structured:
        if result.get("structured_output") is None:
            raise ProviderError("Claude Code returned no structured output", "invalid")
        text = json.dumps(result["structured_output"], ensure_ascii=False)
    else:
        text = str(result.get("result") or "")
    log.info("Claude Code answered in %.0fs", (result.get("duration_ms") or 0) / 1000)
    return Reply(text, result.get("usage") or {}, limits)


def _reset(limits: dict) -> str:
    if not limits.get("resetsAt"):
        return ""
    return f"; it resets {datetime.fromtimestamp(limits['resetsAt'], ZoneInfo(settings()['site']['timezone'])):%a %I:%M %p}"
