from __future__ import annotations

from pathlib import Path

import pytest

from neon.config import (
    DEFAULT_MODEL,
    DEFAULT_OLLAMA_HOST,
    ConfigError,
    Settings,
    VoiceSettings,
    load_settings,
    normalize_ollama_host,
)
from tests.conftest import ROOT


VOICE_KEYS = (
    "NEON_STT_MODEL",
    "NEON_STT_LANGUAGE",
    "NEON_MIC_DEVICE",
    "NEON_SILENCE_SECONDS",
    "NEON_MAX_LISTEN_SECONDS",
    "NEON_SPEECH_THRESHOLD",
    "NEON_TTS",
    "NEON_TTS_VOICE",
    "NEON_TTS_RATE",
)


def write_env(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_when_env_file_is_missing(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "missing.env", environ={})
    assert settings.provider == "ollama"
    assert settings.model == DEFAULT_MODEL
    assert settings.ollama_host == DEFAULT_OLLAMA_HOST
    assert settings.data_dir == tmp_path.resolve() / "data"
    assert settings.history_file == tmp_path.resolve() / "data" / "history.json"
    assert settings.max_steps == 6
    assert settings.request_timeout == 120.0
    assert settings.voice == VoiceSettings()
    assert settings.models_dir == tmp_path.resolve() / "data" / "models"


def test_reads_values_from_env_file(tmp_path: Path) -> None:
    env = write_env(
        tmp_path,
        "# comment\n"
        "NEON_PROVIDER=mock\n"
        'NEON_MODEL="qwen3:4b"\n'
        "OLLAMA_HOST=http://192.168.1.5:11434\n"
        "NEON_DATA_DIR=store\n"
        "NEON_MAX_STEPS=3\n"
        "OLLAMA_TIMEOUT=30\n",
    )
    settings = load_settings(env, environ={})
    assert settings == Settings(
        provider="mock",
        model="qwen3:4b",
        ollama_host="http://192.168.1.5:11434",
        data_dir=tmp_path.resolve() / "store",
        max_steps=3,
        request_timeout=30.0,
    )


def test_environment_overrides_env_file(tmp_path: Path) -> None:
    env = write_env(tmp_path, "NEON_PROVIDER=ollama\nNEON_MODEL=llama3.2\n")
    settings = load_settings(env, environ={"NEON_PROVIDER": "mock"})
    assert settings.provider == "mock"
    assert settings.model == "llama3.2"


def test_os_environ_is_used_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEON_MODEL", "from-environment")
    assert load_settings(tmp_path / "missing.env").model == "from-environment"


def test_overrides_beat_everything(tmp_path: Path) -> None:
    env = write_env(tmp_path, "NEON_PROVIDER=ollama\n")
    settings = load_settings(
        env,
        environ={"NEON_PROVIDER": "ollama"},
        overrides={"NEON_PROVIDER": "mock", "NEON_MODEL": None},
    )
    assert settings.provider == "mock"
    assert settings.model == DEFAULT_MODEL


def test_blank_values_fall_back_to_defaults(tmp_path: Path) -> None:
    env = write_env(tmp_path, "NEON_PROVIDER=\nNEON_MODEL=   \nOLLAMA_HOST=\nNEON_MAX_STEPS=\n")
    settings = load_settings(env, environ={})
    assert settings.provider == "ollama"
    assert settings.model == DEFAULT_MODEL
    assert settings.ollama_host == DEFAULT_OLLAMA_HOST
    assert settings.max_steps == 6


def test_provider_is_case_insensitive(tmp_path: Path) -> None:
    assert load_settings(None, environ={"NEON_PROVIDER": " MOCK "}).provider == "mock"


def test_env_file_with_utf8_bom(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_bytes(b"\xef\xbb\xbfNEON_PROVIDER=mock\r\nNEON_MODEL=llama3.2\r\n")
    settings = load_settings(path, environ={})
    assert settings.provider == "mock"
    assert settings.model == "llama3.2"


def test_absolute_data_dir_is_kept(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    settings = load_settings(None, environ={"NEON_DATA_DIR": str(target)})
    assert settings.data_dir == target


def test_relative_data_dir_uses_base_dir(tmp_path: Path) -> None:
    settings = load_settings(None, environ={"NEON_DATA_DIR": "d"}, base_dir=tmp_path)
    assert settings.data_dir == tmp_path.resolve() / "d"


def test_invalid_provider_is_a_clear_error() -> None:
    with pytest.raises(ConfigError, match="ollama, mock"):
        load_settings(None, environ={"NEON_PROVIDER": "openai"})


@pytest.mark.parametrize("value", ["0", "-2", "abc", "51", "2.5"])
def test_invalid_max_steps(value: str) -> None:
    with pytest.raises(ConfigError, match="NEON_MAX_STEPS"):
        load_settings(None, environ={"NEON_MAX_STEPS": value})


@pytest.mark.parametrize("value", ["0", "-1", "soon", "inf", "nan"])
def test_invalid_timeout(value: str) -> None:
    with pytest.raises(ConfigError, match="OLLAMA_TIMEOUT"):
        load_settings(None, environ={"OLLAMA_TIMEOUT": value})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://localhost:11434", "http://localhost:11434"),
        ("http://127.0.0.1:11434/", "http://127.0.0.1:11434"),
        ("localhost:11434", "http://localhost:11434"),
        ("127.0.0.1", "http://127.0.0.1:11434"),
        ("0.0.0.0", "http://127.0.0.1:11434"),
        ("0.0.0.0:8080", "http://127.0.0.1:8080"),
        ("https://ollama.example.com/", "https://ollama.example.com"),
        ("http://example.com/ollama/", "http://example.com/ollama"),
        ("http://[::1]:11434", "http://[::1]:11434"),
        ("", DEFAULT_OLLAMA_HOST),
    ],
)
def test_normalize_ollama_host(raw: str, expected: str) -> None:
    assert normalize_ollama_host(raw) == expected


@pytest.mark.parametrize("raw", ["ftp://example.com", "http://host:notaport", "http://"])
def test_invalid_ollama_host(raw: str) -> None:
    with pytest.raises(ConfigError, match="OLLAMA_HOST"):
        normalize_ollama_host(raw)


def test_env_example_is_valid_and_complete() -> None:
    example = ROOT / ".env.example"
    settings = load_settings(example, environ={})
    assert settings.provider == "ollama"
    text = example.read_text(encoding="utf-8")
    for key in ("NEON_PROVIDER", "NEON_MODEL", "OLLAMA_HOST", "OLLAMA_TIMEOUT", "NEON_DATA_DIR", "NEON_MAX_STEPS",
                "NEON_CITY"):  # fmt: skip
        assert f"{key}=" in text
    assert settings.model == "qwen3:4b"
    assert "ollama pull qwen3:4b" in text
    assert settings.city == ""
    assert settings.voice == VoiceSettings()
    for key in VOICE_KEYS:
        assert f"\n{key}=" in text


def test_the_default_model_is_qwen3() -> None:
    assert DEFAULT_MODEL == "qwen3:4b"
    assert load_settings(None, environ={}).model == "qwen3:4b"
    assert load_settings(None, environ={"NEON_MODEL": "llama3.2"}).model == "llama3.2"  # still allowed


@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "qwen3-coder:480b-cloud", "deepseek-v3.1:671b-cloud", "kimi:cloud"])
def test_online_models_are_refused(model: str) -> None:
    with pytest.raises(ConfigError) as info:
        load_settings(None, environ={"NEON_MODEL": model})
    assert str(info.value) == (
        f"NEON_MODEL={model} is an online model that runs on Ollama's servers, not on your computer. "
        "Neon only uses free models on your own computer: set NEON_MODEL=qwen3:4b (or llama3.2)"
    )


@pytest.mark.parametrize("model", ["qwen3:4b", "llama3.2", "mistral-nemo:12b", "cloudy-model:7b", "my-cloud-helper"])
def test_local_models_are_fine(model: str) -> None:
    assert load_settings(None, environ={"NEON_MODEL": model}).model == model


def test_home_city() -> None:
    assert load_settings(None, environ={"NEON_CITY": "  Navi   Mumbai "}).city == "Navi Mumbai"
    assert load_settings(None, environ={"NEON_CITY": ""}).city == ""


def test_gitignore_keeps_secrets_and_data_out_of_git() -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines
    assert "!.env.example" in lines
    assert "data/" in lines


# -- voice settings ---------------------------------------------------------------


def test_voice_defaults() -> None:
    voice = load_settings(None, environ={}).voice
    assert voice == VoiceSettings(
        stt_model="base.en",
        stt_language="en",
        mic_device=None,
        silence_seconds=1.0,
        max_listen_seconds=15.0,
        speech_threshold=0.01,
        tts="auto",
        tts_voice="",
        tts_rate=0,
    )


def test_reads_voice_values_from_env_file(tmp_path: Path) -> None:
    env = write_env(
        tmp_path,
        "NEON_STT_MODEL=small\n"
        "NEON_STT_LANGUAGE=HI\n"
        "NEON_MIC_DEVICE=Headset\n"
        "NEON_SILENCE_SECONDS=1.5\n"
        "NEON_MAX_LISTEN_SECONDS=20\n"
        "NEON_SPEECH_THRESHOLD=0.02\n"
        "NEON_TTS=on\n"
        "NEON_TTS_VOICE=Zira\n"
        "NEON_TTS_RATE=-2\n",
    )
    assert load_settings(env, environ={}).voice == VoiceSettings(
        stt_model="small",
        stt_language="hi",
        mic_device="Headset",
        silence_seconds=1.5,
        max_listen_seconds=20.0,
        speech_threshold=0.02,
        tts="auto",
        tts_voice="Zira",
        tts_rate=-2,
    )


def test_blank_voice_values_fall_back_to_defaults(tmp_path: Path) -> None:
    env = write_env(tmp_path, "".join(f"{key}=\n" for key in VOICE_KEYS))
    assert load_settings(env, environ={}).voice == VoiceSettings()


def test_voice_environment_overrides_env_file(tmp_path: Path) -> None:
    env = write_env(tmp_path, "NEON_STT_MODEL=tiny.en\nNEON_TTS=off\n")
    voice = load_settings(env, environ={"NEON_STT_MODEL": "small.en"}).voice
    assert (voice.stt_model, voice.tts) == ("small.en", "off")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("tiny.en", "tiny.en"),
        ("Small.EN", "small.en"),
        ("turbo", "turbo"),
        ("distil-large-v3", "distil-large-v3"),
        ("Systran/faster-whisper-small.en", "Systran/faster-whisper-small.en"),
        (r"C:\Users\malhar\models\whisper", r"C:\Users\malhar\models\whisper"),
    ],
)
def test_speech_models(raw: str, expected: str) -> None:
    assert load_settings(None, environ={"NEON_STT_MODEL": raw}).voice.stt_model == expected


def test_unknown_speech_model() -> None:
    with pytest.raises(ConfigError, match=r"NEON_STT_MODEL must be one of: tiny.en, tiny, base.en.*'huge'"):
        load_settings(None, environ={"NEON_STT_MODEL": "huge"})


@pytest.mark.parametrize("language", ["en", "hi", "yue", "auto", "AUTO"])
def test_speech_languages(language: str) -> None:
    environ = {"NEON_STT_MODEL": "small", "NEON_STT_LANGUAGE": language}
    assert load_settings(None, environ=environ).voice.stt_language == language.lower()


@pytest.mark.parametrize("language", ["english", "e", "en-US", "12"])
def test_invalid_speech_language(language: str) -> None:
    with pytest.raises(ConfigError, match="NEON_STT_LANGUAGE must be a language code"):
        load_settings(None, environ={"NEON_STT_MODEL": "small", "NEON_STT_LANGUAGE": language})


@pytest.mark.parametrize(("model", "suggestion"), [("base.en", "base"), ("distil-small.en", "small")])
def test_english_only_model_with_another_language(model: str, suggestion: str) -> None:
    with pytest.raises(ConfigError) as info:
        load_settings(None, environ={"NEON_STT_MODEL": model, "NEON_STT_LANGUAGE": "hi"})
    message = str(info.value)
    assert f"NEON_STT_MODEL={model} only understands English" in message
    assert message.endswith(f"such as {suggestion}")


@pytest.mark.parametrize(("raw", "expected"), [("2", 2), ("0", 0), (" 12 ", 12), ("Jabra", "Jabra"), ("-1", "-1")])
def test_microphone_device(raw: str, expected: int | str) -> None:
    assert load_settings(None, environ={"NEON_MIC_DEVICE": raw}).voice.mic_device == expected


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("NEON_SILENCE_SECONDS", "soon", "NEON_SILENCE_SECONDS must be a number"),
        ("NEON_SILENCE_SECONDS", "0.1", "NEON_SILENCE_SECONDS must be between 0.3 and 5"),
        ("NEON_SILENCE_SECONDS", "nan", "NEON_SILENCE_SECONDS must be between"),
        ("NEON_MAX_LISTEN_SECONDS", "2", "NEON_MAX_LISTEN_SECONDS must be between 3 and 120"),
        ("NEON_MAX_LISTEN_SECONDS", "inf", "NEON_MAX_LISTEN_SECONDS must be between"),
        ("NEON_SPEECH_THRESHOLD", "0", "NEON_SPEECH_THRESHOLD must be between 0.0001 and 0.5"),
        ("NEON_SPEECH_THRESHOLD", "1", "NEON_SPEECH_THRESHOLD must be between"),
        ("NEON_TTS", "loud", "NEON_TTS must be one of: auto, off"),
        ("NEON_TTS_RATE", "11", "NEON_TTS_RATE must be between -10 and 10"),
        ("NEON_TTS_RATE", "1.5", "NEON_TTS_RATE must be a whole number"),
    ],
)
def test_invalid_voice_values(key: str, value: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_settings(None, environ={key: value})


def test_silence_must_be_shorter_than_the_limit() -> None:
    environ = {"NEON_SILENCE_SECONDS": "4", "NEON_MAX_LISTEN_SECONDS": "4"}
    with pytest.raises(ConfigError, match=r"NEON_SILENCE_SECONDS \(4\) must be shorter than NEON_MAX_LISTEN_SECONDS \(4\)"):
        load_settings(None, environ=environ)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("auto", "auto"), ("ON", "auto"), ("yes", "auto"), ("1", "auto"), ("off", "off"), ("No", "off"), ("false", "off"), ("0", "off")],
)
def test_speech_output_switch(raw: str, expected: str) -> None:
    assert load_settings(None, environ={"NEON_TTS": raw}).voice.tts == expected
