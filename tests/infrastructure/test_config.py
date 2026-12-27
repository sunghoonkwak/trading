import sys
from json import JSONDecodeError
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from infrastructure import config


def test_config_manager_returns_default_for_missing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_ROOT", str(tmp_path))

    assert config.load_json(config.ConfigFile.MEMO, default=[]) == []


def test_config_manager_preserves_read_only_files(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_ROOT", str(tmp_path))

    with pytest.raises(ValueError, match="read-only"):
        config.save_json(config.ConfigFile.STRATEGY_CONFIG, {})


def test_config_manager_strict_load_raises_for_invalid_json(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_ROOT", str(tmp_path))
    (tmp_path / config.ConfigFile.STRATEGY_HISTORY.filename).write_text(
        "not-json", encoding="utf-8"
    )

    with pytest.raises(JSONDecodeError):
        config.load_json(config.ConfigFile.STRATEGY_HISTORY, default=[], strict=True)


def test_file_lock_serializes_concurrent_memo_updates(monkeypatch, tmp_path):
    import threading

    monkeypatch.setattr(config, "CONFIG_ROOT", str(tmp_path))
    config.save_json(config.ConfigFile.MEMO, {"2026-07-15": []})

    def worker(idx: int):
        with config.file_lock(config.ConfigFile.MEMO):
            data = config.load_json(config.ConfigFile.MEMO, default={})
            data.setdefault("2026-07-15", []).append(f"entry-{idx}")
            config.save_json(config.ConfigFile.MEMO, data)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    final = config.load_json(config.ConfigFile.MEMO, default={})
    assert sorted(final["2026-07-15"]) == sorted(f"entry-{i}" for i in range(10))
