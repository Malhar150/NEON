"""The terminal chat, run in-process and as a real subprocess (MockProvider only)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import httpx
import pytest

import cli
from neon.config import Settings
from neon.core import build_agent
from neon.llm import MockProvider, OllamaProvider
from neon.pc.mock import FakeWindows
from neon.voice import VoiceSession
from tests.conftest import ROOT


def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    lines: list[str],
    *extra_args: str,
) -> tuple[int, str, str]:
    monkeypatch.setenv("NEON_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(line + "\n" for line in lines)))
    args = ["--env-file", str(tmp_path / "missing.env"), *extra_args]
    if "--provider" not in extra_args:
        args += ["--provider", "mock"]
    code = cli.main(args)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_scripted_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, fixed_now: datetime
) -> None:
    code, out, err = run_cli(
        monkeypatch,
        capsys,
        tmp_path,
        [
            "what time is it?",
            "calculate (2 + 3) * 4",
            "add note buy milk",
            "list my notes",
            "search for python news",
            "/reset",
            "/exit",
            "this line is never read",
        ],
    )
    assert code == 0
    assert "NEON v0.6.0 (text mode)" in out
    assert "Model: mock (rule-based)" in out
    assert "Neon> It is Sunday, 4 October 2026, 18:30 local time" in out
    assert '  [skill] calculator {"expression": "(2 + 3) * 4"}' in out
    assert "Neon> (2 + 3) * 4 = 20" in out
    assert "Neon> Saved note #1: buy milk" in out
    assert "1. buy milk (added " in out
    assert '  [skill] web_search {"query": "python news"}  (failed)' in out
    assert "Neon> Sorry, that didn't work: I couldn't search the web just now" in out  # no internet in tests
    assert "Conversation history cleared. Your notes are kept." in out
    assert out.rstrip().endswith("Goodbye.")
    assert "never read" not in out
    assert "Traceback" not in out + err

    data = tmp_path / "data"
    notes = json.loads((data / "notes.json").read_text(encoding="utf-8"))
    assert [note["text"] for note in notes["notes"]] == ["buy milk"]
    history = json.loads((data / "history.json").read_text(encoding="utf-8"))
    assert history["messages"] == []


def test_history_persists_between_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    run_cli(monkeypatch, capsys, tmp_path, ["calculate 1+1", "/exit"])
    history = json.loads((tmp_path / "data" / "history.json").read_text(encoding="utf-8"))
    assert [m["role"] for m in history["messages"]] == ["user", "assistant", "tool", "assistant"]


def test_help_and_unknown_commands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, ["/help", "/HELP extra", "/dance", "", "   ", "/quit"])
    assert code == 0
    assert out.count("Commands:") == 2
    for text in ("/help", "/reset", "/exit", "Skills Neon can use:", "calculator", "add_note", "web_search"):
        assert text in out
    assert "Unknown command /dance. Type /help to see the commands." in out


def test_end_of_input_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, out, _ = run_cli(monkeypatch, capsys, tmp_path, [])
    assert code == 0
    assert out.rstrip().endswith("Goodbye.")


def test_env_file_is_used(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    env = tmp_path / "project" / ".env"
    env.parent.mkdir()
    env.write_text("NEON_PROVIDER=mock\nNEON_DATA_DIR=my-data\n", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO("add note from env\n/exit\n"))
    assert cli.main(["--env-file", str(env)]) == 0
    out = capsys.readouterr().out
    assert "Using the offline mock provider" in out
    assert (tmp_path / "project" / "my-data" / "notes.json").exists()


def test_configuration_errors_are_reported_without_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("NEON_MAX_STEPS", "lots")
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, ["hi"])
    assert code == 2
    assert "Configuration error: NEON_MAX_STEPS must be a whole number" in err
    assert "Traceback" not in out + err


def test_startup_failure_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def explode(settings: Settings) -> None:
        raise OSError("disk on fire")

    monkeypatch.setattr(cli, "build_agent", lambda settings, provider=None, **kwargs: explode(settings))
    code, _, err = run_cli(monkeypatch, capsys, tmp_path, ["hi"])
    assert code == 1
    assert "Could not start Neon: disk on fire" in err


def test_unreachable_ollama_gives_a_clear_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    def offline_ollama(settings: Settings) -> OllamaProvider:
        return OllamaProvider(
            model=settings.model, host=settings.ollama_host, transport=httpx.MockTransport(refuse)
        )

    monkeypatch.setattr(cli, "create_provider", offline_ollama)
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, ["hello", "/exit"], "--provider", "ollama")
    assert code == 0
    assert "Model: ollama (qwen3:4b)" in out
    assert "Warning: Can't reach Ollama at http://127.0.0.1:11434" in out
    assert "Neon> Can't reach Ollama at http://127.0.0.1:11434" in out
    assert "NEON_PROVIDER=mock" in out
    assert "Traceback" not in out + err
    history = tmp_path / "data" / "history.json"
    assert not history.exists() or json.loads(history.read_text(encoding="utf-8"))["messages"] == []


def test_unexpected_errors_keep_the_chat_alive(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    replies = iter([RuntimeError("kaboom"), "recovered"])

    def flaky(settings: Settings) -> MockProvider:
        def respond(messages: object, tools: object) -> object:
            return next(replies)

        return MockProvider(responder=respond)

    monkeypatch.setattr(cli, "create_provider", flaky)
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, ["one", "two", "/exit"])
    assert code == 0
    assert "Neon> Sorry, something went wrong: kaboom" in out
    assert "Neon> recovered" in out
    assert "Traceback" not in out + err


def test_ctrl_c_at_the_prompt_exits(tmp_path: Path) -> None:
    agent = build_agent(Settings(provider="mock", data_dir=tmp_path))
    written: list[str] = []

    def read(prompt: str) -> str:
        raise KeyboardInterrupt

    assert cli.run_repl(agent, read=read, write=written.append) == 0
    assert written[-1] == "Goodbye."


def test_ctrl_c_during_a_reply_is_survivable(tmp_path: Path) -> None:
    agent = build_agent(
        Settings(provider="mock", data_dir=tmp_path),
        provider=MockProvider([KeyboardInterrupt(), "back again"]),
    )
    inputs = iter(["first", "second", "/exit"])
    written: list[str] = []
    assert cli.run_repl(agent, read=lambda prompt: next(inputs), write=written.append) == 0
    assert "(interrupted)" in written
    assert "Neon> back again" in written


def test_pc_commands_run_at_once_even_with_the_mock_provider(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, fake_pc: FakeWindows
) -> None:
    code, out, err = run_cli(
        monkeypatch,
        capsys,
        tmp_path,
        ["open notepad", "volume up", "play lofi beats on youtube", "open downloads", "/exit"],
    )
    assert code == 0, err
    assert '  [skill] open_app {"name": "notepad"}' in out
    assert "Neon> Opened Notepad." in out
    assert "Neon> Turned the volume up by about 10%." in out
    assert 'Neon> Opened YouTube results for "lofi beats" in your browser.' in out
    assert "Neon> Opened Downloads." in out
    assert fake_pc.started == [
        "notepad.exe",
        "https://www.youtube.com/results?search_query=lofi+beats",
        "shell:Downloads",
    ]


def test_pc_commands_say_plainly_that_they_need_windows(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, out, err = run_cli(monkeypatch, capsys, tmp_path, ["open file explorer", "/exit"])
    assert code == 0, err
    assert '  [skill] open_app {"name": "file explorer"}  (failed)' in out
    assert "Neon> PC control only works on Windows, so nothing was done." in out
    assert "has been opened" not in out


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])
    assert info.value.code == 0
    assert "NEON 0.6.0" in capsys.readouterr().out


def test_cli_as_a_subprocess(tmp_path: Path) -> None:
    """Run ``python cli.py`` exactly as a user would, from another folder."""
    env = {
        **os.environ,
        "NEON_PROVIDER": "mock",
        "NEON_DATA_DIR": str(tmp_path / "data"),
        "PYTHONIOENCODING": "utf-8",
    }
    completed = subprocess.run(
        [sys.executable, str(ROOT / "cli.py"), "--env-file", str(tmp_path / "missing.env")],
        input="what is 6*7?\nadd note café ☕\nlist notes\n/help\n/reset\n/exit\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=tmp_path,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Neon> 6*7 = 42" in completed.stdout
    assert "Neon> Saved note #1: café ☕" in completed.stdout
    assert "Conversation history cleared." in completed.stdout
    assert "Goodbye." in completed.stdout
    assert "Traceback" not in completed.stdout + completed.stderr
    assert completed.stderr == ""  # the log goes to the file, not the terminal
    saved = (tmp_path / "data" / "neon.log").read_text(encoding="utf-8")
    assert "NEON 0.6.0 started" in saved and "Mode: text | provider mock" in saved


@pytest.mark.skipif(sys.platform == "win32", reason="on Windows this would really open Notepad")
def test_pc_commands_as_a_subprocess(tmp_path: Path) -> None:
    """``python cli.py --provider mock`` answers PC commands at once, and honestly, off Windows."""
    completed = subprocess.run(
        [sys.executable, str(ROOT / "cli.py"), "--provider", "mock", "--env-file", str(tmp_path / "missing.env")],
        input="open file explorer\nvolume up\n/exit\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "NEON_DATA_DIR": str(tmp_path / "data"), "PYTHONIOENCODING": "utf-8"},
        cwd=tmp_path,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.count("Neon> PC control only works on Windows, so nothing was done.") == 2
    assert completed.stderr == ""


# -- Stage 5: the model fallback and reminders -------------------------------------------------

ORIGINAL_RUN_REPL = cli.run_repl


def test_a_missing_model_falls_back_with_a_note(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def ollama(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:latest"}]})
        assert json.loads(request.content)["model"] == "llama3.2"
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "Hi there!"}})

    def fake_ollama(settings: Settings) -> OllamaProvider:
        return OllamaProvider(model=settings.model, host=settings.ollama_host, transport=httpx.MockTransport(ollama))

    monkeypatch.setattr(cli, "create_provider", fake_ollama)
    code, out, _err = run_cli(monkeypatch, capsys, tmp_path, ["hello", "/exit"], "--provider", "ollama")
    assert code == 0
    assert "Model: ollama (llama3.2)" in out
    assert (
        "Note: The model qwen3:4b isn't downloaded yet, so Neon is using llama3.2 for now. "
        "For smarter answers, run: ollama pull qwen3:4b"
    ) in out
    assert "Warning:" not in out
    assert "Neon> Hi there!" in out


def test_reminders_are_set_from_the_terminal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, out, _err = run_cli(
        monkeypatch,
        capsys,
        tmp_path,
        ["remind me in 20 minutes to drink water", "set a timer for 5 minutes", "list my reminders", "/help", "/exit"],
    )
    assert code == 0
    assert '  [skill] set_reminder {"text": "drink water", "when": "in 20 minutes"}' in out
    assert "Neon> OK, I'll remind you at " in out
    assert "(in 20 minutes): drink water. It only goes off while Neon is open." in out
    assert "Neon> You have 2 reminders:" in out
    assert cli.REMINDERS_NOTE in out  # in /help
    saved = json.loads((tmp_path / "data" / "reminders.json").read_text(encoding="utf-8"))
    assert [item["kind"] for item in saved["reminders"]] == ["reminder", "timer"]


def test_a_late_reminder_goes_off_when_the_terminal_chat_starts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from datetime import timedelta

    from neon.reminders import REMINDER, ReminderBook

    due = datetime.now().astimezone() - timedelta(hours=1)
    ReminderBook(tmp_path / "data" / "reminders.json").add(REMINDER, "call mom", due, due)
    lines = iter(["/exit"])
    gone_off = threading.Event()

    def read(prompt: str) -> str:
        assert gone_off.wait(10), "the late reminder did not go off"
        return next(lines)

    real_alert = cli.reminder_alert

    def alert(write, voice):  # type: ignore[no-untyped-def]
        inner = real_alert(write, voice, show_prompt=lambda: None)

        def wrapped(message, reminder):  # type: ignore[no-untyped-def]
            inner(message, reminder)
            gone_off.set()

        return wrapped

    monkeypatch.setattr(cli, "reminder_alert", alert)
    monkeypatch.setattr(cli, "run_repl", lambda agent, voice=None: ORIGINAL_RUN_REPL(agent, read=read, voice=voice))
    code, out, _err = run_cli(monkeypatch, capsys, tmp_path, [])
    assert code == 0
    assert "Neon> Sorry, this one is late (it was due at " in out
    assert "Reminder: call mom." in out


def test_reminder_alert_prints_and_speaks() -> None:
    from neon.reminders import REMINDER, Reminder
    from neon.voice.mock import FakeMicrophone, MockSTT, MockTTS

    now = datetime.now().astimezone()
    reminder = Reminder(1, REMINDER, "drink water", now, now)
    written: list[str] = []
    prompts: list[str] = []
    tts = MockTTS()
    voice = VoiceSession(FakeMicrophone(), MockSTT(), tts)

    alert = cli.reminder_alert(written.append, voice, show_prompt=lambda: prompts.append("You> "))
    alert("Reminder: drink water.", reminder)  # while Neon is busy: no prompt to show again
    assert written == ["Neon> Reminder: drink water."]
    assert prompts == []
    assert tts.spoken == ["Reminder: drink water."]

    cli._at_prompt.set()  # while the chat waits for typing
    try:
        alert("Reminder: drink water.", reminder)
    finally:
        cli._at_prompt.clear()
    assert written[-1] == "\nNeon> Reminder: drink water."
    assert prompts == ["You> "]
