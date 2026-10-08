"""OllamaProvider against a fake Ollama server (httpx.MockTransport, no network)."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest

from neon.config import Settings
from neon.llm import LLMConnectionError, LLMError, MockProvider, Notice, OllamaProvider, ToolCall, create_provider
from neon.llm.ollama import _is_loopback

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "description": "Evaluate math.",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
        },
    }
]
MESSAGES = [
    {"role": "system", "content": "You are NEON."},
    {"role": "user", "content": "what is 6*7?"},
]

Reply = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]


class FakeOllama:
    """Replays queued responses and records every request."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.replies:
            raise AssertionError(f"unexpected request: {request.method} {request.url}")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply) and not isinstance(reply, httpx.Response):
            return reply(request)
        return reply

    def payload(self, index: int) -> dict[str, Any]:
        return json.loads(self.requests[index].content)


def chat_reply(content: str = "", tool_calls: list[dict[str, Any]] | None = None) -> httpx.Response:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return httpx.Response(200, json={"model": "llama3.2", "message": message, "done": True})


def make_provider(fake: FakeOllama, model: str = "llama3.2") -> OllamaProvider:
    return OllamaProvider(
        model=model,
        host="http://127.0.0.1:11434",
        timeout=7,
        transport=httpx.MockTransport(fake),
    )


def test_request_uses_api_chat_with_tools_and_no_streaming() -> None:
    fake = FakeOllama(chat_reply("42"))
    make_provider(fake).chat(MESSAGES, TOOLS)
    request = fake.requests[0]
    assert request.method == "POST"
    assert request.url == "http://127.0.0.1:11434/api/chat"
    payload = fake.payload(0)
    assert payload["model"] == "llama3.2"
    assert payload["stream"] is False
    assert payload["tools"] == TOOLS
    assert payload["messages"] == MESSAGES


def test_plain_reply() -> None:
    response = make_provider(FakeOllama(chat_reply("  Hello!  "))).chat(MESSAGES, TOOLS)
    assert response.content == "Hello!"
    assert response.tool_calls == []


def test_native_tool_call() -> None:
    fake = FakeOllama(
        chat_reply(tool_calls=[{"function": {"name": "calculator", "arguments": {"expression": "6*7"}}}])
    )
    response = make_provider(fake).chat(MESSAGES, TOOLS)
    assert response.tool_calls == [ToolCall("calculator", {"expression": "6*7"})]


def test_native_tool_call_with_string_arguments_and_id() -> None:
    fake = FakeOllama(
        chat_reply(
            tool_calls=[
                {
                    "id": "call_1",
                    "function": {"name": "calculator", "arguments": '{"expression": "1+1"}'},
                },
                {"function": "not-a-dict"},
            ]
        )
    )
    response = make_provider(fake).chat(MESSAGES, TOOLS)
    assert response.tool_calls == [ToolCall("calculator", {"expression": "1+1"}, id="call_1")]


def test_json_tool_call_in_plain_text_is_parsed_leniently() -> None:
    fake = FakeOllama(chat_reply('{"name": "calculator", "parameters": {"expression": "6*7"}}'))
    response = make_provider(fake).chat(MESSAGES, TOOLS)
    assert response.tool_calls == [ToolCall("calculator", {"expression": "6*7"})]


def test_text_is_not_parsed_for_tools_when_none_were_offered() -> None:
    text = '{"name": "calculator", "arguments": {}}'
    response = make_provider(FakeOllama(chat_reply(text))).chat(MESSAGES)
    assert response.content == text
    assert response.tool_calls == []


def test_thinking_is_stripped() -> None:
    fake = FakeOllama(chat_reply("<think>Let me think.</think>\nIt's 42."))
    assert make_provider(fake).chat(MESSAGES, TOOLS).content == "It's 42."


def test_history_with_tool_calls_is_sent_in_ollama_format() -> None:
    fake = FakeOllama(chat_reply("It is 42."))
    history = MESSAGES + [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "calculator", "arguments": "oops"}}],
        },
        {"role": "tool", "content": "6*7 = 42", "tool_name": "calculator"},
    ]
    make_provider(fake).chat(history, TOOLS)
    sent = fake.payload(0)["messages"]
    assert sent[2]["tool_calls"] == [{"function": {"name": "calculator", "arguments": {}}}]
    assert sent[3] == {"role": "tool", "content": "6*7 = 42", "tool_name": "calculator"}


def test_unreachable_server_gives_a_friendly_message() -> None:
    fake = FakeOllama(httpx.ConnectError("connection refused"))
    with pytest.raises(LLMConnectionError) as info:
        make_provider(fake).chat(MESSAGES, TOOLS)
    message = str(info.value)
    assert "Can't reach Ollama at http://127.0.0.1:11434" in message
    assert "ollama serve" in message
    assert "NEON_PROVIDER=mock" in message


def test_connect_timeout_counts_as_unreachable() -> None:
    fake = FakeOllama(httpx.ConnectTimeout("timed out"))
    with pytest.raises(LLMConnectionError, match="Can't reach Ollama"):
        make_provider(fake).chat(MESSAGES, TOOLS)


def test_read_timeout_suggests_raising_the_limit() -> None:
    fake = FakeOllama(httpx.ReadTimeout("slow"))
    with pytest.raises(LLMError, match="within 7 seconds.*OLLAMA_TIMEOUT"):
        make_provider(fake).chat(MESSAGES, TOOLS)


def test_other_transport_errors_are_wrapped() -> None:
    fake = FakeOllama(httpx.RemoteProtocolError("server hung up"))
    with pytest.raises(LLMConnectionError, match="server hung up"):
        make_provider(fake).chat(MESSAGES, TOOLS)


def test_missing_model_suggests_ollama_pull() -> None:
    fake = FakeOllama(
        httpx.Response(404, json={"error": 'model "qwen3:4b" not found, try pulling it first'})
    )
    with pytest.raises(LLMError, match="ollama pull qwen3:4b"):
        make_provider(fake, model="qwen3:4b").chat(MESSAGES, TOOLS)


def test_wrong_url_404_is_not_reported_as_missing_model() -> None:
    fake = FakeOllama(httpx.Response(404, text="404 page not found"))
    with pytest.raises(LLMError, match="HTTP 404") as info:
        make_provider(fake).chat(MESSAGES, TOOLS)
    assert "ollama pull" not in str(info.value)


def test_server_error() -> None:
    fake = FakeOllama(httpx.Response(500, json={"error": "out of memory"}))
    with pytest.raises(LLMError, match=r"HTTP 500\): out of memory"):
        make_provider(fake).chat(MESSAGES, TOOLS)


def test_invalid_json_body() -> None:
    fake = FakeOllama(httpx.Response(200, text="<html>not json</html>"))
    with pytest.raises(LLMError, match="not valid JSON"):
        make_provider(fake).chat(MESSAGES, TOOLS)


@pytest.mark.parametrize(
    "body",
    [{"error": "something broke"}, {"done": True}, ["a", "list"]],
)
def test_unexpected_bodies(body: Any) -> None:
    fake = FakeOllama(httpx.Response(200, json=body))
    with pytest.raises(LLMError):
        make_provider(fake).chat(MESSAGES, TOOLS)


def test_model_without_tool_support_falls_back_to_json_prompting() -> None:
    fake = FakeOllama(
        httpx.Response(400, json={"error": "registry.ollama.ai/library/gemma2:2b does not support tools"}),
        chat_reply('{"name": "calculator", "arguments": {"expression": "6*7"}}'),
        chat_reply("6 times 7 is 42."),
    )
    provider = make_provider(fake, model="gemma2:2b")

    first = provider.chat(MESSAGES, TOOLS)
    assert first.tool_calls == [ToolCall("calculator", {"expression": "6*7"})]
    assert "tools" in fake.payload(0)
    retry = fake.payload(1)
    assert "tools" not in retry
    assert retry["messages"][0]["role"] == "system"
    assert retry["messages"][0]["content"].startswith("You are NEON.")
    assert "To use a tool, reply with ONLY a JSON object" in retry["messages"][0]["content"]
    assert "- calculator: Evaluate math." in retry["messages"][0]["content"]

    # Later calls go straight to JSON prompting, and tool traffic is shown as text.
    history = MESSAGES + [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "calculator", "arguments": {"expression": "6*7"}}}],
        },
        {"role": "tool", "content": "6*7 = 42", "tool_name": "calculator"},
    ]
    second = provider.chat(history, TOOLS)
    assert second.content == "6 times 7 is 42."
    assert len(fake.requests) == 3
    sent = fake.payload(2)
    assert "tools" not in sent
    assert sent["messages"][2] == {
        "role": "assistant",
        "content": '{"name": "calculator", "arguments": {"expression": "6*7"}}',
    }
    assert sent["messages"][3] == {"role": "user", "content": "[Result from calculator]\n6*7 = 42"}


def test_json_prompting_adds_a_system_message_when_missing() -> None:
    fake = FakeOllama(
        httpx.Response(400, json={"error": "model does not support tools"}),
        chat_reply("hi"),
    )
    make_provider(fake).chat([{"role": "user", "content": "hello"}], TOOLS)
    messages = fake.payload(1)["messages"]
    assert messages[0]["role"] == "system"
    assert messages[1] == {"role": "user", "content": "hello"}


def tags(*names: str) -> httpx.Response:
    return httpx.Response(200, json={"models": [{"name": name, "model": name} for name in names]})


def test_health_check_ok() -> None:
    fake = FakeOllama(tags("llama3.2:latest", "qwen3:4b"))
    assert make_provider(fake).health_check() == []
    assert fake.requests[0].url.path == "/api/tags"


def test_health_check_exact_tag() -> None:
    assert make_provider(FakeOllama(tags("qwen3:4b")), model="qwen3:4b").health_check() == []


def test_health_check_reports_missing_model() -> None:
    provider = make_provider(FakeOllama(tags("qwen3:4b")))
    warnings = provider.health_check()
    assert warnings == [
        "The model llama3.2 isn't downloaded yet, so Neon can't answer questions. "
        "To download it, run: ollama pull llama3.2"
    ]
    assert not isinstance(warnings[0], Notice)  # a real problem: Neon can't answer
    assert provider.model == "llama3.2"


def test_missing_model_falls_back_to_llama() -> None:
    fake = FakeOllama(tags("llama3.2:latest", "nomic-embed-text:latest"), chat_reply("Hi!"))
    provider = make_provider(fake, model="qwen3:4b")
    warnings = provider.health_check()
    assert warnings == [
        "The model qwen3:4b isn't downloaded yet, so Neon is using llama3.2 for now. "
        "For smarter answers, run: ollama pull qwen3:4b"
    ]
    assert isinstance(warnings[0], Notice)  # a tip: Neon still works
    assert provider.model == "llama3.2"
    assert provider.configured_model == "qwen3:4b"
    assert provider.describe() == "ollama (llama3.2)"
    provider.chat(MESSAGES, TOOLS)
    assert fake.payload(1)["model"] == "llama3.2"


def test_fallback_uses_the_size_that_is_downloaded() -> None:
    provider = make_provider(FakeOllama(tags("llama3.2:1b")), model="qwen3:4b")
    check = provider.check_model()
    assert check.fallback == "llama3.2:1b"
    assert provider.model == "llama3.2:1b"
    assert check.problem == "The model qwen3:4b isn't downloaded yet, so Neon is using llama3.2:1b for now."
    assert check.fix == "For smarter answers, run: ollama pull qwen3:4b"


def test_no_fallback_when_nothing_is_downloaded() -> None:
    provider = make_provider(FakeOllama(tags()), model="qwen3:4b")
    check = provider.check_model()
    assert not check.ok
    assert check.fallback == ""
    assert check.fix == "To download it, run: ollama pull qwen3:4b"
    assert provider.model == "qwen3:4b"


def test_check_model_ready() -> None:
    check = make_provider(FakeOllama(tags("qwen3:4b")), model="qwen3:4b").check_model()
    assert check.ok
    assert check.message == ""


def test_check_model_unreachable_has_the_fix_apart() -> None:
    check = make_provider(FakeOllama(httpx.ConnectError("refused"))).check_model()
    assert check.problem == "Can't reach Ollama at http://127.0.0.1:11434."
    assert "open the Ollama app" in check.fix


def test_requests_ask_thinking_models_not_to_think() -> None:
    fake = FakeOllama(chat_reply("42"), chat_reply("43"))
    provider = make_provider(fake, model="qwen3:4b")
    provider.chat(MESSAGES, TOOLS)
    provider.chat(MESSAGES, [])
    assert fake.payload(0)["think"] is False
    assert fake.payload(1)["think"] is False  # also without tools


def test_think_option_is_dropped_when_ollama_rejects_it() -> None:
    fake = FakeOllama(
        httpx.Response(400, json={"error": 'invalid value for "think"'}),
        chat_reply("Hello!"),
        chat_reply("Again."),
    )
    provider = make_provider(fake)
    assert provider.chat(MESSAGES, TOOLS).content == "Hello!"
    assert "think" in fake.payload(0)
    assert "think" not in fake.payload(1)
    assert provider.chat(MESSAGES, TOOLS).content == "Again."
    assert "think" not in fake.payload(2)  # remembered


def test_qwen3_thinking_is_never_shown() -> None:
    replies = [
        "<think>\n\n</think>\n\nIt's 42.",  # qwen3 with thinking turned off
        "<think>The user wants 6*7. That is 42.</think>It's 42.",
        "The user wants 6*7.</think>It's 42.",  # the opening tag was lost
        "<THINK>hmm</THINK> It's 42.",
    ]
    for content in replies:
        response = make_provider(FakeOllama(chat_reply(content)), model="qwen3:4b").chat(MESSAGES, TOOLS)
        assert response.content == "It's 42."


def test_health_check_reports_unreachable_server() -> None:
    warnings = make_provider(FakeOllama(httpx.ConnectError("refused"))).health_check()
    assert len(warnings) == 1
    assert "Can't reach Ollama" in warnings[0]


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(500, text="boom"),
        httpx.Response(200, text="nope"),
        httpx.Response(200, json=[1]),
        httpx.Response(200, json={"models": 5}),
    ],
)
def test_health_check_reports_odd_replies(reply: httpx.Response) -> None:
    warnings = make_provider(FakeOllama(reply)).health_check()
    assert len(warnings) == 1
    assert "OLLAMA_HOST" in warnings[0]


def test_create_provider_from_settings() -> None:
    provider = create_provider(
        Settings(provider="ollama", model="qwen3:4b", ollama_host="http://10.0.0.2:11434", request_timeout=9)
    )
    assert isinstance(provider, OllamaProvider)
    assert (provider.model, provider.host, provider.timeout) == ("qwen3:4b", "http://10.0.0.2:11434", 9)
    assert provider.describe() == "ollama (qwen3:4b)"
    provider.close()
    assert isinstance(create_provider(Settings(provider="mock")), MockProvider)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://localhost:11434", True),
        ("http://[::1]:11434", True),
        ("http://192.168.1.20:11434", False),
        ("https://ollama.example.com", False),
    ],
)
def test_loopback_detection(url: str, expected: bool) -> None:
    assert _is_loopback(url) is expected


# -- the tip for a bigger model -----------------------------------------------------------------


def test_health_check_suggests_a_bigger_model_on_a_big_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    from neon.llm import sizing

    monkeypatch.setattr(sizing, "total_ram_gb", lambda: 15.8)
    provider = make_provider(FakeOllama(tags("qwen3:4b", "llama3.2:latest")), model="qwen3:4b")
    warnings = provider.health_check()
    assert warnings == [
        (
            "Your computer has 16 GB of memory, enough for a bigger model that gives better answers. "
            "To use it, run: ollama pull qwen3:8b and then put NEON_MODEL=qwen3:8b in .env."
        )
    ]
    assert isinstance(warnings[0], Notice)  # a tip, shown in grey: Neon works as it is
    assert provider.model == "qwen3:4b"  # never switched by itself


def test_no_tip_on_a_small_computer_or_with_the_bigger_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from neon.llm import sizing

    monkeypatch.setattr(sizing, "total_ram_gb", lambda: 8.0)
    assert make_provider(FakeOllama(tags("qwen3:4b")), model="qwen3:4b").health_check() == []
    monkeypatch.setattr(sizing, "total_ram_gb", lambda: 32.0)
    assert make_provider(FakeOllama(tags("qwen3:8b")), model="qwen3:8b").health_check() == []


def test_no_tip_while_using_the_fallback_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from neon.llm import sizing

    monkeypatch.setattr(sizing, "total_ram_gb", lambda: 32.0)
    warnings = make_provider(FakeOllama(tags("llama3.2:latest")), model="qwen3:4b").health_check()
    assert len(warnings) == 1 and "ollama pull qwen3:4b" in warnings[0]
