import json
from pathlib import Path

import pytest

import main


def test_main_always_opens_gui(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched: list[bool] = []
    configured: list[bool] = []
    monkeypatch.setattr(main, "_launch_gui", lambda: launched.append(True))
    # Never let tests overwrite the real main.log or reconfigure root logging.
    monkeypatch.setattr(
        main, "configure_logging", lambda *_: configured.append(True)
    )

    main.main()

    assert configured == [True]
    assert launched == [True]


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
