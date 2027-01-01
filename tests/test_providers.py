"""Run the real SDKs against a local stub, to check requests, parsing and cost records."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from automation.providers import AnthropicProvider, GeminiProvider, ProviderError
from automation.writer import SCHEMA


@pytest.fixture
def stub():
    requests, replies = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, dict(self.headers), body))
            kind, payload = replies.pop(0)
            data = payload.encode()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", requests, replies
    server.shutdown()


def sse(text, stop="end_turn", model="claude-opus-5-6"):
    usage = {"input_tokens": 1000, "output_tokens": 1, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 3000,
             "server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 0}}
    events = [
        {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [],
                                              "stop_reason": None, "stop_sequence": None, "usage": usage}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 500}},
        {"type": "message_stop"}]
    return "text/event-stream", "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


@pytest.fixture
def claude(stub, budget, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", stub[0])
    return AnthropicProvider(budget)


def test_anthropic_structured_request(claude, stub, budget):
    stub[2].append(sse('{"ok": true}'))
    assert claude.complete("writing", "sys", "sources", "task", SCHEMA) == {"ok": True}
    _, headers, body = stub[1][0]
    assert body["model"] == "claude-opus-5-6" and body["output_config"]["format"]["schema"] == SCHEMA
    assert body["output_config"]["effort"] == "medium" and "temperature" not in body and "thinking" not in body
    assert body["fallbacks"] == "default" and "server-side-fallback" in headers["anthropic-beta"]
    assert body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    call = budget.calls[0]
    assert (call["input_tokens"], call["output_tokens"], call["cache_read_tokens"]) == (1000, 500, 3000)
    assert call["cost_usd"] == pytest.approx((1000 * 4 + 2000 * 5 + 3000 * 0.2 + 500 * 20) / 1e6 + 0.02)


def test_anthropic_search_resumes_a_paused_turn(claude, stub, budget):
    stub[2].extend([sse("URL: https://a.com\n", "pause_turn", "claude-sonnet-5-6"), sse("URL: https://b.com", model="claude-sonnet-5-6")])
    text = claude.complete("research", "sys", "", "find", searches=4)
    assert "a.com" in text and "b.com" in text and len(budget.calls) == 2
    assert stub[1][0][2]["tools"] == [{"type": "web_search_20260318", "name": "web_search", "max_uses": 4}]
    assert stub[1][1][2]["messages"][-1]["role"] == "assistant"


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_anthropic_incomplete_answers_are_errors(claude, stub, budget, stop):
    stub[2].append(sse("{}", stop))
    with pytest.raises(ProviderError, match=stop):
        claude.complete("writing", "s", "", "t", SCHEMA)
    assert budget.spent > 0


def test_anthropic_schema_failure_is_retried(claude, stub):
    stub[2].extend([sse("{", "schema_enforcement_failed"), sse('{"ok": 1}')])
    assert claude.complete("review", "s", "", "t", SCHEMA) == {"ok": 1}


def test_gemini_request(stub, budget, monkeypatch):
    from automation.common import settings
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", stub[0])
    monkeypatch.setitem(settings(), "provider", "gemini")
    stub[2].append(("application/json", json.dumps({
        "id": "i1", "status": "completed", "model": "gemini-4-carbon", "created": "2027-01-01T00:00:00Z", "updated": "2027-01-01T00:00:00Z",
        "steps": [{"type": "model_output", "content": [{"type": "text", "text": '{"ok": true}'}]}],
        "usage": {"total_input_tokens": 1000, "total_cached_tokens": 400, "total_output_tokens": 100, "total_thought_tokens": 50, "total_tokens": 1150}})))
    assert GeminiProvider(budget).complete("writing", "sys", "src", "task", SCHEMA) == {"ok": True}
    body = stub[1][0][2]
    assert body["model"] == "gemini-4-carbon" and body["system_instruction"] == "sys" and body["store"] is False
    assert body["response_format"]["schema"] == SCHEMA and body["generation_config"]["thinking_level"] == "medium"
    assert budget.spent == pytest.approx((600 * 4 + 400 * 0.2 + 150 * 20) / 1e6)
