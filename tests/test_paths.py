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


def test_dated_output_is_in_the_output_folder_of_the_working_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    path = paths.dated_output("2026-11-06", "_analyze_result.xlsx")

    assert path == Path("output", "2026-11-06_analyze_result.xlsx")
    assert (tmp_path / "output").is_dir()


def test_entering_the_data_dir_moves_old_dated_files_into_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # restored after the test
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path))
    for name in (
        "2026-11-02_stock_data.xlsx", "2026-11-02_calculate_report.xlsx",
        "2026-11-02_analyze_result.xlsx", "2026-11-02_analysis_report.html",
        "2026-10-30_daily_report.eml",
        # Not dated outputs: kept where they are.
        "etf_200.xlsx", "focus.xlsx", "main.log", "notes_2026-11-02_analyze_result.xlsx",
    ):
        (tmp_path / name).write_text(name, encoding="utf-8")
    # A newer copy already in output wins over the old one.
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "2026-11-02_analysis_report.html").write_text("new", encoding="utf-8")

    paths.enter_data_dir()

    assert sorted(p.name for p in (tmp_path / "output").iterdir()) == [
        "2026-10-30_daily_report.eml", "2026-11-02_analysis_report.html",
        "2026-11-02_analyze_result.xlsx", "2026-11-02_calculate_report.xlsx",
        "2026-11-02_stock_data.xlsx",
    ]
    assert (tmp_path / "output" / "2026-11-02_analysis_report.html").read_text(
        encoding="utf-8"
    ) == "new"
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == [
        "2026-11-02_analysis_report.html", "etf_200.xlsx", "focus.xlsx", "main.log",
        "notes_2026-11-02_analyze_result.xlsx",
    ]
    assert paths.move_dated_files_to_output(tmp_path) == 0
