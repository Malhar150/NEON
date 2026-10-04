from __future__ import annotations

import json
from pathlib import Path

import pytest

from neon.storage import atomic_write_json, quarantine, read_json


def test_round_trip_creates_folders(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b" / "data.json"
    atomic_write_json(target, {"text": "héllo", "n": [1, 2]})
    assert read_json(target, default=None) == {"text": "héllo", "n": [1, 2]}
    assert "héllo" in target.read_text(encoding="utf-8")


def test_missing_file_returns_a_fresh_default(tmp_path: Path) -> None:
    default = {"items": []}
    value = read_json(tmp_path / "missing.json", default)
    value["items"].append(1)
    assert default == {"items": []}


def test_unserializable_data_never_touches_the_file(tmp_path: Path) -> None:
    target = tmp_path / "data.json"
    atomic_write_json(target, {"ok": True})
    with pytest.raises(TypeError):
        atomic_write_json(target, {"bad": object()})
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
    assert [p.name for p in tmp_path.iterdir()] == ["data.json"]


def test_failed_replace_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "data.json"
    atomic_write_json(target, {"v": 1})

    def broken(src: str, dst: str) -> None:
        raise OSError("nope")

    monkeypatch.setattr("neon.storage.os.replace", broken)
    with pytest.raises(OSError):
        atomic_write_json(target, {"v": 2})
    monkeypatch.undo()
    assert read_json(target, None) == {"v": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["data.json"]


def test_transient_permission_error_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import neon.storage as storage

    real_replace = storage.os.replace
    attempts = {"count": 0}

    def flaky(src: str, dst: str) -> None:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError("file in use")
        real_replace(src, dst)

    monkeypatch.setattr(storage.os, "replace", flaky)
    atomic_write_json(tmp_path / "data.json", {"v": 3})
    monkeypatch.undo()
    assert attempts["count"] == 3
    assert read_json(tmp_path / "data.json", None) == {"v": 3}


def test_corrupt_file_is_quarantined(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    target = tmp_path / "data.json"
    target.write_bytes(b"\xff\xfe not json")
    assert read_json(target, default=[]) == []
    assert not target.exists()
    backups = list(tmp_path.glob("data.json.corrupt-*"))
    assert len(backups) == 1
    assert "was not valid JSON" in caplog.text


def test_quarantine_never_overwrites_a_backup(tmp_path: Path) -> None:
    first = tmp_path / "x.json"
    first.write_text("1", encoding="utf-8")
    backup_one = quarantine(first)
    first.write_text("2", encoding="utf-8")
    backup_two = quarantine(first)
    assert backup_one is not None and backup_two is not None
    assert backup_one != backup_two
    assert {backup_one.read_text(encoding="utf-8"), backup_two.read_text(encoding="utf-8")} == {"1", "2"}
    assert quarantine(tmp_path / "missing.json") is None
