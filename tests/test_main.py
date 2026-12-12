import json
from pathlib import Path

import pytest

import main


def test_main_opens_gui_in_the_working_folder(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Restored after the test, since main() changes the current directory.
    monkeypatch.chdir(tmp_path)
    working = tmp_path / "work"
    monkeypatch.setenv("STOCK_ANALYZER_DATA_DIR", str(working))
    launched: list[Path] = []
    configured: list[bool] = []
    monkeypatch.setattr(main, "_launch_gui", lambda: launched.append(Path.cwd()))
    # Never let tests overwrite the real main.log or reconfigure root logging.
    monkeypatch.setattr(
        main, "configure_logging", lambda *_: configured.append(True)
    )

    main.main([])

    assert configured == [True]
    assert launched == [working.resolve()]


def test_missing_standard_streams_write_to_devnull(monkeypatch: pytest.MonkeyPatch) -> None:
    # A windowed executable starts with no stdout or stderr.
    monkeypatch.setattr(main.sys, "stdout", None)
    monkeypatch.setattr(main.sys, "stderr", None)

    main._ensure_standard_streams()

    for stream in (main.sys.stdout, main.sys.stderr):
        assert stream is not None
        stream.write("progress")
        stream.close()


def test_existing_standard_streams_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    stdout, stderr = object(), object()
    monkeypatch.setattr(main.sys, "stdout", stdout)
    monkeypatch.setattr(main.sys, "stderr", stderr)

    main._ensure_standard_streams()

    assert (main.sys.stdout, main.sys.stderr) == (stdout, stderr)


def test_configure_logging_defaults_to_the_shipped_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    applied: list[dict[str, object]] = []
    monkeypatch.setattr(main.logging.config, "dictConfig", applied.append)

    main.configure_logging()

    (config,) = applied
    assert config["handlers"]["file"]["filename"] == "main.log"


def test_the_log_survives_a_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.log").write_text("earlier run\n", encoding="utf-8")
    settings = json.loads(main.resource_path("logging_config.json").read_text(encoding="utf-8"))
    configurator = main.logging.config.DictConfigurator(settings)

    handler = configurator.configure_handler(
        {**configurator.config["handlers"]["file"], "formatter": None}
    )
    handler.emit(main.logging.LogRecord("x", 20, "", 0, "this run", None, None))
    handler.close()

    assert (tmp_path / "main.log").read_text(encoding="utf-8") == "earlier run\nthis run\n"


def test_configure_logging_loads_dict_config_from_json(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = {"version": 1, "disable_existing_loggers": False}
    config_path = tmp_path / "logging.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    applied: list[dict[str, object]] = []
    monkeypatch.setattr(main.logging.config, "dictConfig", applied.append)

    main.configure_logging(config_path)

    assert applied == [config]


def test_version_matches_pyproject_and_changelog() -> None:
    import re

    root = Path(main.__file__).resolve().parent
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    (project_version,) = re.findall(r'^version = "([^"]+)"$', pyproject, re.M)
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    released = re.findall(r"^## (\d+\.\d+\.\d+) - \d{4}-\d{2}-\d{2}$", changelog, re.M)

    assert main.APP_VERSION == project_version
    assert released[0] == main.APP_VERSION


def test_smoke_test_flag_opens_and_closes_the_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STOCK_ANALYZER_DATA_DIR", str(tmp_path / "work"))
    monkeypatch.setattr(main, "configure_logging", lambda *_: None)
    monkeypatch.setattr(main, "_launch_gui", lambda: pytest.fail("the GUI should not stay open"))
    ran: list[float] = []
    monkeypatch.setattr(main, "smoke_test", lambda: ran.append(1.0) or 0)

    assert main.main([main.SMOKE_TEST_FLAG]) == 0
    assert ran == [1.0]


def test_smoke_test_builds_and_closes_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    gui = Mock()
    monkeypatch.setattr("src.gui.StockAnalyzerGUI", Mock(return_value=gui))
    assert main.smoke_test(0.5) == 0
    gui.root.after.assert_called_once_with(500, gui.root.destroy)
    gui.run.assert_called_once_with()
