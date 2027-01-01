"""AI provider abstraction. Models get no tools and return text or schema-constrained JSON."""
from __future__ import annotations

import json
import os
import time

import jsonschema

from . import claude_cli
from .budget import Budget, PlanBudget
from .common import ProviderError, log, settings


class Provider:
    name = ""
    retry_kinds: tuple[str, ...] = ()  # the API SDKs already retry failed requests themselves
    retry_wait = 20

    def __init__(self, budget: Budget):
        self.budget = budget

    def complete(self, role: str, system: str, context: str, task: str, schema: dict | None = None):
        """Run one request. `context` is the large, reusable part and is cached when possible."""
        cfg = settings()["models"][self.name][role]
        chars = len(system) + len(context) + len(task) + (len(json.dumps(schema)) if schema else 0)
        attempts = settings()["max_attempts_per_call"]
        for attempt in range(1, attempts + 1):
            self.budget.authorize(cfg["model"], chars, cfg["max_output_tokens"])
            log.info("model call role=%s model=%s", role, cfg["model"])
            try:
                text = self._call(role, cfg, system, context, task, schema)
                if schema is None:
                    return text
                reply = json.loads(text)
                jsonschema.validate(reply, schema)
                return reply
            except (json.JSONDecodeError, jsonschema.ValidationError) as exc:
                failure = ProviderError(f"{role} did not return valid JSON: {str(exc).splitlines()[0][:200]}", "invalid")
            except ProviderError as exc:
                if exc.kind not in self.retry_kinds:
                    raise
                failure = exc
            log.warning("%s attempt %d failed: %s", role, attempt, failure)
            if attempt < attempts and failure.kind == "temporary":
                time.sleep(self.retry_wait)
        raise failure

    def _call(self, role, cfg, system, context, task, schema) -> str:
        raise NotImplementedError


class ClaudeCodeCLIProvider(Provider):
    """The installed Claude Code program, signed in with a Claude subscription. Needs no API key."""
    name = "claude_cli"
    retry_kinds = ("temporary", "invalid")
    budget: PlanBudget

    def verify(self) -> None:
        """Confirm sign-in and billing with one tiny call before sending any real work."""
        self.exe = claude_cli.find()
        claude_cli.check_auth(self.exe)
        check = settings()["plan_limits"]["check_model"]
        reply = self._run("check", check, "low", 1000, "Reply with one word.", "Say ready.", None)
        claude_cli.require_no_extra_billing(reply)
        log.info("Claude Code is ready: subscription sign-in, extra usage billing off, limits used %s", reply.used)

    def _run(self, role, model, effort, max_output, system, text, schema) -> claude_cli.Reply:
        seconds = min(settings()["plan_limits"]["call_timeout_minutes"] * 60, self.budget.seconds_left())
        usage: dict = {}
        try:
            reply = claude_cli.call(self.exe, model=model, effort=effort, system=system, text=text, schema=schema,
                                    timeout=seconds, max_output=max_output)
            usage = reply.usage
            return reply
        finally:  # failed calls count towards the limit too
            self.budget.record(role, model, input=usage.get("input_tokens") or 0, output=usage.get("output_tokens") or 0,
                               cache_write=usage.get("cache_creation_input_tokens") or 0,
                               cache_read=usage.get("cache_read_input_tokens") or 0)

    def _call(self, role, cfg, system, context, task, schema) -> str:
        return self._run(role, cfg["model"], cfg["effort"], cfg["max_output_tokens"], system,
                         f"{context}\n\n{task}".strip(), schema).text


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, budget: Budget):
        super().__init__(budget)
        import anthropic
        self.sdk = anthropic
        self.client = anthropic.Anthropic(timeout=600.0, max_retries=3)

    def _call(self, role, cfg, system, context, task, schema) -> str:
        content = []
        if context:
            content.append({"type": "text", "text": context, "cache_control": {"type": "ephemeral"}})
        content.append({"type": "text", "text": task})
        messages = [{"role": "user", "content": content}]
        output: dict = {"effort": cfg["effort"]}
        if schema:
            output["format"] = {"type": "json_schema", "schema": schema}
        params = {
            "model": cfg["model"], "max_tokens": cfg["max_output_tokens"], "system": system,
            "output_config": output,
            # If a safety classifier declines, the API retries on a fallback model. Haiku has none.
            **({} if "haiku" in cfg["model"] else
               {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}),
        }
        try:
            with self.client.beta.messages.stream(messages=messages, **params) as stream:
                reply = stream.get_final_message()
        except self.sdk.AuthenticationError as exc:
            raise ProviderError("Anthropic rejected the API key") from exc
        except self.sdk.RateLimitError as exc:
            raise ProviderError("Anthropic rate limit persisted after retries") from exc
        except self.sdk.APIStatusError as exc:
            raise ProviderError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
        except self.sdk.APIConnectionError as exc:
            raise ProviderError("could not reach the Anthropic API") from exc
        usage = reply.usage
        model = reply.model if reply.model in settings()["pricing"] else cfg["model"]
        self.budget.record(
            role, model, input=usage.input_tokens, output=usage.output_tokens,
            cache_write=usage.cache_creation_input_tokens or 0, cache_read=usage.cache_read_input_tokens or 0)
        if reply.stop_reason == "schema_enforcement_failed":
            return ""  # treated as invalid JSON and retried
        if reply.stop_reason != "end_turn":
            raise ProviderError(f"{role} stopped early: {reply.stop_reason}")
        return "".join(b.text for b in reply.content if b.type == "text")


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, budget: Budget):
        super().__init__(budget)
        from google import genai
        from google.genai import types
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                                   http_options=types.HttpOptions(timeout=600_000))

    def _call(self, role, cfg, system, context, task, schema) -> str:
        body = {
            "model": cfg["model"], "input": f"{context}\n\n{task}".strip(),
            "system_instruction": system, "store": False,
            "generation_config": {"thinking_level": cfg["effort"],
                                  "max_output_tokens": cfg["max_output_tokens"]},
        }
        if schema:
            body["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
        try:
            reply = self.client.interactions.create(**body)
        except Exception as exc:  # the SDK has several unrelated error bases
            raise ProviderError(f"Gemini API error: {type(exc).__name__}: {str(exc)[:300]}") from exc
        usage = reply.usage
        if usage:
            cached = usage.total_cached_tokens or 0
            self.budget.record(
                role, cfg["model"],
                input=max((usage.total_input_tokens or 0) - cached, 0),
                output=(usage.total_output_tokens or 0) + (usage.total_thought_tokens or 0),
                cache_read=cached)
        if reply.status != "completed":
            raise ProviderError(f"{role} stopped early: {reply.status}")
        return reply.output_text or ""


KEYS = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}


def get_provider(budget: Budget) -> Provider:
    """Return the configured provider. There is no fallback from one provider to another."""
    name = settings()["provider"]
    if name == "claude_cli":
        provider = ClaudeCodeCLIProvider(budget)
        provider.verify()
        return provider
    if not os.environ.get(KEYS[name]):
        raise ProviderError(f"{KEYS[name]} is not set. It is only needed because BLOG_AI_PROVIDER is {name}; "
                            "the default, claude_cli, needs no key.", "auth")
    return {"anthropic": AnthropicProvider, "gemini": GeminiProvider}[name](budget)
