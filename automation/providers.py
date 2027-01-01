"""AI provider abstraction. Models return text or schema-constrained JSON, nothing else.

The only tool a model ever gets is the provider's hosted web search.
"""
from __future__ import annotations

import json
import os

from .budget import Budget
from .common import log, settings


class ProviderError(Exception):
    pass


class Provider:
    name = ""

    def __init__(self, budget: Budget):
        self.budget = budget

    def complete(self, role: str, system: str, context: str, task: str,
                 schema: dict | None = None, searches: int = 0):
        """Run one request. `context` is the large, reusable part and is cached when possible."""
        cfg = settings()["models"][self.name][role]
        chars = len(system) + len(context) + len(task) + (len(json.dumps(schema)) if schema else 0)
        attempts = 2 if schema else 1
        for attempt in range(1, attempts + 1):
            self.budget.authorize(cfg["model"], chars, cfg["max_output_tokens"], searches)
            log.info("model call role=%s model=%s", role, cfg["model"])
            text = self._call(role, cfg, system, context, task, schema, searches)
            if schema is None:
                return text
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                log.warning("%s returned invalid JSON (attempt %d)", role, attempt)
        raise ProviderError(f"{role} did not return valid JSON")

    def _call(self, role, cfg, system, context, task, schema, searches) -> str:
        raise NotImplementedError


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, budget: Budget):
        super().__init__(budget)
        import anthropic
        self.sdk = anthropic
        self.client = anthropic.Anthropic(timeout=600.0, max_retries=3)

    def _call(self, role, cfg, system, context, task, schema, searches) -> str:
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
        if searches:
            params["tools"] = [{"type": "web_search_20260318", "name": "web_search", "max_uses": searches}]
        text = ""
        for _ in range(4):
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
            server = usage.server_tool_use
            model = reply.model if reply.model in settings()["pricing"] else cfg["model"]
            self.budget.record(
                role, model, input=usage.input_tokens, output=usage.output_tokens,
                cache_write=usage.cache_creation_input_tokens or 0,
                cache_read=usage.cache_read_input_tokens or 0,
                searches=(server.web_search_requests or 0) if server else 0)
            blocks = [b.text for b in reply.content if b.type == "text"]
            text += "\n".join(blocks)
            if reply.stop_reason != "pause_turn":
                break
            messages.append({"role": "assistant", "content": reply.content})
            if reply.container:
                params["container"] = reply.container.id
            self.budget.authorize(cfg["model"], sum(len(c["text"]) for c in content),
                                  cfg["max_output_tokens"], searches)
        if reply.stop_reason == "schema_enforcement_failed":
            return ""  # treated as invalid JSON and retried
        if reply.stop_reason != "end_turn":
            raise ProviderError(f"{role} stopped early: {reply.stop_reason}")
        return blocks[-1] if schema and blocks else text


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, budget: Budget):
        super().__init__(budget)
        from google import genai
        from google.genai import types
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                                   http_options=types.HttpOptions(timeout=600_000))

    def _call(self, role, cfg, system, context, task, schema, searches) -> str:
        body = {
            "model": cfg["model"], "input": f"{context}\n\n{task}".strip(),
            "system_instruction": system, "store": False,
            "generation_config": {"thinking_level": cfg["effort"],
                                  "max_output_tokens": cfg["max_output_tokens"]},
        }
        if schema:
            body["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
        if searches:
            body["tools"] = [{"type": "google_search"}]
            body["input"] += f"\n\nUse at most {searches} searches."
        try:
            reply = self.client.interactions.create(**body)
        except Exception as exc:  # the SDK has several unrelated error bases
            raise ProviderError(f"Gemini API error: {type(exc).__name__}: {str(exc)[:300]}") from exc
        usage = reply.usage
        if usage:
            cached = usage.total_cached_tokens or 0
            used = sum(g.count or 0 for g in usage.grounding_tool_count or [])
            self.budget.record(
                role, cfg["model"],
                input=max((usage.total_input_tokens or 0) + (usage.total_tool_use_tokens or 0) - cached, 0),
                output=(usage.total_output_tokens or 0) + (usage.total_thought_tokens or 0),
                cache_read=cached, searches=used)
        if reply.status != "completed":
            raise ProviderError(f"{role} stopped early: {reply.status}")
        return reply.output_text or ""


KEYS = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}


def get_provider(budget: Budget) -> Provider:
    name = settings()["provider"]
    if not os.environ.get(KEYS[name]):
        raise ProviderError(f"{KEYS[name]} is not set. Add it as a GitHub Actions secret "
                            "(Settings > Secrets and variables > Actions) or set it locally.")
    return {"anthropic": AnthropicProvider, "gemini": GeminiProvider}[name](budget)
