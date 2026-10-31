import os
import sys
from pathlib import Path

import pytest

from src import paths


@pytest.fixture
def no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)


def test_app_dir_is_the_project_folder_from_source() -> None:
    assert paths.app_dir() == Path(paths.__file__).resolve().parent.parent
    assert paths.resource_path("logging_config.json") == (
        paths.app_dir() / "logging_config.json"
    )


def test_frozen_executable_uses_its_folder_and_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app" / "StockAnalyzer.exe"))
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "bundle"), raising=False)

    assert paths.app_dir() == (tmp_path / "app").resolve()
    assert paths.resource_path("logging_config.json") == (
        tmp_path / "bundle" / "logging_config.json"
    )


def test_data_dir_defaults_to_the_program_folder(no_override: None) -> None:
    assert paths.data_dir() == paths.app_dir()
    assert not paths.data_dir_from_environment()


def test_saved_data_dir_is_used_and_survives_other_settings(
    no_override: None, tmp_path: Path
) -> None:
    paths.save_settings({"other": 1})

    paths.set_data_dir(tmp_path / "work")

    assert paths.data_dir() == tmp_path / "work"
    assert paths.load_settings() == {"other": 1, "data_dir": str(tmp_path / "work")}


def test_environment_overrides_the_saved_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    paths.set_data_dir(tmp_path / "saved")
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path / "env"))

    assert paths.data_dir() == tmp_path / "env"
    assert paths.data_dir_from_environment()


@pytest.mark.parametrize("content", ["not json", "[1, 2]", '{"data_dir": 5}', '{"data_dir": ""}'])
def test_unusable_settings_fall_back_to_the_program_folder(
    no_override: None, content: str
) -> None:
    paths.settings_path().write_text(content, encoding="utf-8")

    assert paths.data_dir() == paths.app_dir()


def test_unreadable_settings_are_logged(
    no_override: None, caplog: pytest.LogCaptureFixture
) -> None:
    paths.settings_path().write_text("{", encoding="utf-8")

    assert paths.load_settings() == {}
    assert "無法讀取設定檔" in caplog.text


def test_enter_data_dir_creates_and_enters_the_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "a" / "b"
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(target))

    assert paths.enter_data_dir() == target
    assert Path(os.getcwd()) == target.resolve()


def test_default_cache_and_audit_files_live_in_the_working_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from src.retriever import Retriever
    from src.trading import order_audit_path

    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path / "work"))

    assert order_audit_path() == tmp_path / "work" / "order_audit.jsonl"
    assert Retriever(SimpleNamespace()).price_cache_path == (
        tmp_path / "work" / ".stock_close_cache.sqlite3"
    )
