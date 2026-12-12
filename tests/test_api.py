from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import shioaji as sj

from src.api import ApiManager, ConfigLoader


def test_config_loader_reads_yaml(tmp_path: Path) -> None:
    config_path = tmp_path / "api.yaml"
    config_path.write_text(
        "SecondKey:\n  api_key: public\n  secret_key: private\n",
        encoding="utf-8",
    )

    assert ConfigLoader.load_yaml(config_path) == {
        "SecondKey": {"api_key": "public", "secret_key": "private"}
    }


def test_config_loader_wraps_file_errors(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="Failed to load config"):
        ConfigLoader.load_yaml(tmp_path / "missing.yaml")


@pytest.mark.parametrize(
    ("content", "exception", "message"),
    [
        ("SecondKey: [unterminated", RuntimeError, "Failed to load config"),
        ("- not-a-mapping", ValueError, "must be a YAML mapping"),
    ],
)
def test_config_loader_rejects_invalid_yaml_documents(
    tmp_path: Path,
    content: str,
    exception: type[Exception],
    message: str,
) -> None:
    config_path = tmp_path / "api.yaml"
    config_path.write_text(content, encoding="utf-8")

    with pytest.raises(exception, match=message):
        ConfigLoader.load_yaml(config_path)


def test_config_loader_returns_requested_api_key(tmp_path: Path) -> None:
    config_path = tmp_path / "api.yaml"
    config_path.write_text(
        "SecondKey:\n  api_key: public\n  secret_key: private\n"
        "ThirdKey:\n  api_key: other\n  secret_key: other-secret\n",
        encoding="utf-8",
    )

    assert ConfigLoader.get_api_key(config_path, "ThirdKey") == {
        "api_key": "other",
        "secret_key": "other-secret",
    }


def test_config_loader_raises_when_key_section_is_missing(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "api.yaml"
    config_path.write_text("SecondKey: {}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Key configuration 'Missing' not found"):
        ConfigLoader.get_api_key(config_path, "Missing")


def test_config_loader_rejects_malformed_credentials(tmp_path: Path) -> None:
    config_path = tmp_path / "api.yaml"
    config_path.write_text("SecondKey:\n  api_key: public\n", encoding="utf-8")

    with pytest.raises(ValueError, match="missing: secret_key"):
        ConfigLoader.get_api_key(config_path)


def test_api_manager_login_logout_and_repeated_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    usage_before = SimpleNamespace(
        bytes=1024**2, limit_bytes=10 * 1024**2, remaining_bytes=9 * 1024**2
    )
    usage_after = SimpleNamespace(
        bytes=2 * 1024**2, limit_bytes=10 * 1024**2, remaining_bytes=8 * 1024**2
    )
    api = Mock()
    api.login.return_value = ["account"]
    api.usage.side_effect = [usage_before, usage_after]
    manager = ApiManager()
    monkeypatch.setattr(
        manager.config_loader,
        "get_api_key",
        lambda _, key_name="SecondKey": {
            "api_key": key_name,
            "secret_key": "secret",
        },
    )
    constructor = Mock(return_value=api)
    monkeypatch.setattr("src.api.sj.Shioaji", constructor)

    manager.login(Path("api.yaml"), "ThirdKey")
    assert manager.get_api() is api
    assert manager.is_logged_in
    assert manager.accounts == ["account"]
    assert api.login.call_args.args == ("ThirdKey", "secret")

    manager.login(Path("ignored.yaml"))
    constructor.assert_called_once_with()
    api.login.assert_called_once_with("ThirdKey", "secret")

    manager.logout()
    api.logout.assert_called_once_with()
    assert not manager.is_logged_in
    assert manager.usage is usage_after


def test_api_manager_logout_without_login_is_noop() -> None:
    api = ApiManager()

    api.logout()

    assert api.get_api() is None


def test_api_manager_can_create_simulation_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = Mock()
    api.login.return_value = ["account"]
    api.usage.return_value = SimpleNamespace(
        bytes=0, limit_bytes=1024, remaining_bytes=1024
    )
    constructor = Mock(return_value=api)
    manager = ApiManager()
    monkeypatch.setattr(
        manager.config_loader,
        "get_api_key",
        lambda *_args, **_kwargs: {
            "api_key": "key",
            "secret_key": "secret",
        },
    )
    monkeypatch.setattr("src.api.sj.Shioaji", constructor)

    manager.login(Path("api.yaml"), simulation=True)

    constructor.assert_called_once_with(simulation=True)
    assert manager.get_api() is api


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """The Shioaji client every ApiManager gets; waiting is skipped."""
    api = Mock()
    api.usage.return_value = SimpleNamespace(bytes=0, limit_bytes=1024, remaining_bytes=1024)
    monkeypatch.setattr("src.api.sj.Shioaji", Mock(return_value=api))
    monkeypatch.setattr(
        ConfigLoader, "get_api_key",
        staticmethod(lambda *_: {"api_key": "key", "secret_key": "secret"}),
    )
    monkeypatch.setattr("src.api.time.sleep", Mock())
    return api


def test_login_is_tried_again_after_a_connection_problem(client: Mock) -> None:
    client.login.side_effect = [sj.ShioajiTimeoutError("slow"), ["account"]]
    manager = ApiManager()

    manager.login(Path("api.yaml"))

    assert manager.accounts == ["account"]
    assert client.login.call_count == 2


def test_login_gives_up_after_the_last_retry(client: Mock) -> None:
    client.login.side_effect = ConnectionError("offline")
    manager = ApiManager()

    with pytest.raises(ConnectionError, match="offline"):
        manager.login(Path("api.yaml"))

    assert client.login.call_count == 3
    assert not manager.is_logged_in


def test_a_rejected_key_is_not_tried_again(client: Mock) -> None:
    client.login.side_effect = sj.AuthError("bad key")

    with pytest.raises(sj.AuthError):
        ApiManager().login(Path("api.yaml"))

    client.login.assert_called_once()


def test_unreadable_usage_stops_neither_login_nor_logout(client: Mock) -> None:
    client.usage.side_effect = RuntimeError("usage unavailable")
    manager = ApiManager()

    manager.login(Path("api.yaml"))
    assert manager.is_logged_in
    manager.logout()

    client.logout.assert_called_once_with()
    assert not manager.is_logged_in
