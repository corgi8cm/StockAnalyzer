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

    main.main()

    assert configured == [True]
    assert launched == [working.resolve()]


def test_configure_logging_defaults_to_the_shipped_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    applied: list[dict[str, object]] = []
    monkeypatch.setattr(main.logging.config, "dictConfig", applied.append)

    main.configure_logging()

    (config,) = applied
    assert config["handlers"]["file"]["filename"] == "main.log"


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
