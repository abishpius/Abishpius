"""Claude Code integration, using recorded output shapes from version 2.1. No real calls are made."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from automation import claude_cli, common, mock, providers
from automation.budget import PlanBudget
from automation.claude_cli import parse
from automation.common import ProviderError, settings

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
INIT = {"type": "system", "subtype": "init", "tools": ["StructuredOutput"], "mcp_servers": [], "apiKeySource": "none"}
LIMITS = {"status": "allowed", "overageStatus": "rejected", "isUsingOverage": False,
          "unifiedWindows": {"five_hour": {"utilization": 0.12}, "seven_day": {"utilization": 0.02}}}
DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "ready", "duration_ms": 900,
        "usage": {"input_tokens": 2, "cache_creation_input_tokens": 1100, "cache_read_input_tokens": 0, "output_tokens": 52}}
SIGNED_IN = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "pro", "email": "private@example.com"}


def stream(result=None, limits=None, init=None, error=None):
    events = [{**INIT, **(init or {})}]
    if error:
        events.append({"type": "assistant", "error": error, "message": {}})
    if limits is not False:
        events.append({"type": "rate_limit_event", "rate_limit_info": {**LIMITS, **(limits or {})}})
    return "\n".join(json.dumps(e) for e in [*events, {**DONE, **(result or {})}])


def kind_of(output, code=0, structured=False):
    with pytest.raises(ProviderError) as caught:
        parse(output, code, structured)
    return caught.value.kind


@pytest.fixture
def cli(monkeypatch, tmp_path):
    """A fake Claude Code. `replies` holds (output, exit code) pairs or exceptions; `calls` records what was run."""
    exe = tmp_path / "with space" / "claude.exe"
    exe.parent.mkdir()
    exe.touch()
    monkeypatch.setattr(claude_cli, "find", lambda: str(exe))
    monkeypatch.setattr(providers.time, "sleep", lambda s: None)
    fake = SimpleNamespace(calls=[], replies=[], auth=SIGNED_IN)

    def run(command, **options):
        if command[1:3] == ["auth", "status"]:
            return SimpleNamespace(stdout=json.dumps(fake.auth).encode(), returncode=0)
        fake.calls.append((command, options))
        reply = fake.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(stdout=reply[0].encode(), returncode=reply[1])

    monkeypatch.setattr(claude_cli, "run_quiet", run)
    return fake


@pytest.fixture
def provider(cli):
    cli.replies.append((stream(), 0))
    return providers.get_provider(PlanBudget())


def test_discovery_order(monkeypatch, tmp_path):
    config = tmp_path / "config.json"
    monkeypatch.setattr(claude_cli, "LOCAL_CONFIG", config)
    monkeypatch.setattr(claude_cli.Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    on_path = tmp_path / "bin" / "claude.exe"
    monkeypatch.setattr(claude_cli.shutil, "which", lambda name: str(on_path))
    with pytest.raises(ProviderError, match="not installed"):
        claude_cli.find()
    on_path.parent.mkdir()
    on_path.touch()
    assert claude_cli.find() == str(on_path.resolve()) == json.loads(config.read_text())["claude_path"]
    native = claude_cli.candidates()[0]
    assert native.parent == tmp_path / "home" / ".local" / "bin"
    native.parent.mkdir(parents=True)
    native.touch()
    assert claude_cli.find() == str(on_path.resolve())  # the remembered path is kept while it exists
    on_path.unlink()
    assert claude_cli.find() == str(native.resolve())


def test_call_is_isolated_and_uses_standard_input(provider, cli, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY", "GITHUB_TOKEN", "GIT_ASKPASS", "CLAUDE_CODE_USE_BEDROCK", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "secret-value")
    cli.replies.append((stream({"structured_output": {"ok": True}}), 0))
    assert provider.complete("writing", "system", "SOURCES & | % \"", "TASK", SCHEMA) == {"ok": True}
    command, options = cli.calls[-1]
    assert isinstance(command, list) and not options.get("shell")
    assert options["input"].decode() == 'SOURCES & | % "\n\nTASK' and not any("TASK" in part for part in command)
    value = lambda flag: command[command.index(flag) + 1]
    assert value("--tools") == "" and value("--setting-sources") == "" and json.loads(value("--json-schema")) == SCHEMA
    assert value("--model") == settings()["models"]["claude_cli"]["writing"]["model"]
    assert {"--safe-mode", "--strict-mcp-config", "--no-session-persistence"} <= set(command)
    assert "--bare" not in command and not any("dangerously" in part for part in command)
    assert "secret-value" not in options["env"].values() and not list(options["cwd"].iterdir())
    assert provider.budget.calls[-1]["output_tokens"] == 52 and provider.budget.spent == 0


def test_all_schemas_fit_on_the_command_line():
    from automation import ranking, reviewer, writer
    for name, schema in (("topic_selector", ranking.SCHEMA), ("writer", writer.SCHEMA), ("reviewer", reviewer.SCHEMA)):
        assert len(json.dumps(schema)) + len(common.prompt(name)) < 20_000  # Windows allows 32,767 characters


@pytest.mark.parametrize("auth,kind", [
    ({"loggedIn": False, "authMethod": "none"}, "auth"), ({**SIGNED_IN, "authMethod": "api_key"}, "billing"),
    ({**SIGNED_IN, "subscriptionType": None}, "billing"), ({**SIGNED_IN, "apiProvider": "bedrock"}, "billing")])
def test_sign_in_is_required_before_any_call(cli, auth, kind):
    cli.auth = auth
    with pytest.raises(ProviderError) as caught:
        providers.get_provider(PlanBudget())
    assert caught.value.kind == kind and not cli.calls and "private@" not in str(caught.value)


@pytest.mark.parametrize("limits", [{"overageStatus": "allowed"}, {"overageStatus": None}, False])
def test_generation_stops_unless_extra_billing_is_known_to_be_off(cli, limits):
    cli.replies.append((stream(limits=limits), 0))
    with pytest.raises(ProviderError, match="settings/usage") as caught:
        providers.get_provider(PlanBudget())
    assert caught.value.kind == "billing"


def test_error_classification():
    failed = {"is_error": True, "result": "x"}
    assert kind_of(stream({**failed, "result": "Not logged in · Please run /login"}, False, error="authentication_failed"), 1) == "auth"
    assert kind_of(stream({**failed, "result": "Failed to authenticate: OAuth session expired"}), 1) == "auth"
    assert kind_of(stream({**failed, "result": "You've hit your session limit · resets 3:45pm"}), 1) == "limit"
    assert kind_of(stream(failed, {"status": "rejected", "resetsAt": 1798827600}), 1) == "limit"
    assert kind_of(stream(failed, error="server_error"), 1) == "temporary"
    assert kind_of(stream({"subtype": "error_max_structured_output_retries", "is_error": True}), 1) == "invalid"
    assert kind_of(stream(), 0, structured=True) == "invalid"
    assert kind_of("", 1) == kind_of("not json\n[1]", 0) == "temporary"
    assert kind_of(stream(limits={"isUsingOverage": True})) == "billing"
    assert kind_of(stream(init={"apiKeySource": "ANTHROPIC_API_KEY"})) == "billing"
    assert kind_of(stream(init={"tools": ["Bash"]})) == "billing"


def test_usage_limit_is_not_retried(provider, cli):
    cli.replies.append((stream({"is_error": True, "result": "You've hit your weekly limit"}), 1))
    with pytest.raises(ProviderError, match="usage limit") as caught:
        provider.complete("writing", "s", "", "t", SCHEMA)
    assert caught.value.kind == "limit" and len(cli.calls) == 2  # the sign-in check and one attempt


def test_timeouts_and_bad_answers_are_retried_once(provider, cli):
    cli.replies += [subprocess.TimeoutExpired("claude", 5), (stream({"structured_output": {"ok": True}}), 0)]
    assert provider.complete("writing", "s", "", "t", SCHEMA) == {"ok": True}
    cli.replies += [(stream({"structured_output": {"ok": "not a boolean"}}), 0)] * 2
    with pytest.raises(ProviderError, match="valid JSON"):
        provider.complete("writing", "s", "", "t", SCHEMA)
    assert not cli.replies and len(provider.budget.calls) == 5  # every attempt counts


def test_fable_is_refused(cli):
    with pytest.raises(ProviderError, match="usage credits"):
        claude_cli.call("x", model="claude-fable-5-2", effort="low", system="", text="", schema=None, timeout=1, max_output=1)


def test_default_provider_needs_no_key_and_never_falls_back(cli, monkeypatch):
    assert settings()["provider"] == "claude_cli"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "present")
    cli.auth = {"loggedIn": False}
    with pytest.raises(ProviderError):
        providers.get_provider(PlanBudget())


def test_mock_answers_match_the_real_schemas(budget):
    from automation.main import generate
    result = mock.run(lambda p: generate(SimpleNamespace(topic="", research_only=False), p, []), budget)
    assert result["status"] == "ready"
