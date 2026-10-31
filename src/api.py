from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import shioaji as sj
import yaml

from src.constants import DEFAULT_API_KEY_NAME

logger: logging.Logger = logging.getLogger(__name__)


def stock_contract(api: Any, code: str) -> Any | None:
    """``code``'s stock contract with its name and daily limit prices
    (Shioaji's ``StockInfo``), or ``None`` when Shioaji has no such stock."""
    base = api.contracts.get(code, security_type="STK")
    return None if base is None else api.contracts.info(base)


class ConfigLoader:
    """Load and validate application configuration."""

    @staticmethod
    def load_yaml(path: Path) -> dict[str, object]:
        """Load a YAML mapping from ``path``.

        Raises:
            RuntimeError: If the file cannot be read or parsed.
            ValueError: If the YAML root is not a mapping.
        """
        try:
            with path.open("r", encoding="utf-8") as file:
                config = yaml.safe_load(file)
        except (OSError, yaml.YAMLError) as exc:
            raise RuntimeError(
                f"Failed to load config from {path}: {exc}"
            ) from exc
        if not isinstance(config, Mapping):
            raise ValueError(f"Configuration in {path} must be a YAML mapping.")
        return dict(config)

    @staticmethod
    def get_api_key(
        config_path: Path,
        key_name: str = DEFAULT_API_KEY_NAME,
    ) -> dict[str, str]:
        """Return and validate one API credential section."""
        config = ConfigLoader.load_yaml(config_path)
        if key_name not in config:
            raise ValueError(f"Key configuration '{key_name}' not found in {config_path}")
        credentials = config[key_name]
        if not isinstance(credentials, Mapping):
            raise ValueError(
                f"Key configuration '{key_name}' in {config_path} must be a mapping."
            )
        missing = {"api_key", "secret_key"}.difference(credentials)
        if missing:
            raise ValueError(
                f"Key configuration '{key_name}' is missing: "
                + ", ".join(sorted(missing))
            )
        if not all(
            isinstance(credentials[field], str) and credentials[field].strip()
            for field in ("api_key", "secret_key")
        ):
            raise ValueError(
                f"Key configuration '{key_name}' must contain non-empty "
                "api_key and secret_key strings."
            )
        return {
            "api_key": credentials["api_key"],
            "secret_key": credentials["secret_key"],
        }


class ApiManager:
    """Manage the lifecycle of a Shioaji API session."""

    def __init__(self) -> None:
        """Initialize API Manager."""
        self.api: sj.Shioaji | None = None
        self.config_loader = ConfigLoader()
        self.accounts: object | None = None
        self.usage: Any = None
        self.is_logged_in = False

    def login(
        self,
        key_path: Path,
        key_name: str = DEFAULT_API_KEY_NAME,
        simulation: bool | None = None,
    ) -> sj.Shioaji:
        """Log in and return the active API client."""
        if self.is_logged_in:
            logger.debug("Already logged in to Shioaji API.")
            return self.api
        # Get API credentials
        key = self.config_loader.get_api_key(key_path, key_name)

        self.api = (
            sj.Shioaji()
            if simulation is None
            else sj.Shioaji(simulation=simulation)
        )
        self.accounts = self.api.login(
            key["api_key"],
            key["secret_key"],
        )
        self.usage = self.api.usage()
        self.is_logged_in = True
        logger.info(
            f"已用 {self.usage.bytes / 1024 / 1024:.2f} MB / "
            f"上限 {self.usage.limit_bytes / 1024 / 1024:.0f} MB / "
            f"剩餘 {self.usage.remaining_bytes / 1024 / 1024:.2f} MB"
        )
        return self.api

    def logout(self) -> None:
        """Logout from Shioaji API."""
        if self.api is not None and self.is_logged_in:
            usage = self.api.usage()
            previous_bytes = self.usage.bytes if self.usage is not None else usage.bytes
            consumed_mb = (usage.bytes - previous_bytes) / 1024 / 1024
            logger.info(
                f"已消耗 {consumed_mb:.2f} MB / "
                f"剩餘 {usage.remaining_bytes / 1024 / 1024:.2f} MB"
            )
            self.usage = usage
            self.api.logout()
            self.is_logged_in = False
            logger.info("Logged out from Shioaji API.")
            return
        logger.debug("Not logged in to Shioaji API, no action taken.")

    def get_api(self) -> sj.Shioaji | None:
        """Return the active API client, or ``None`` before login."""
        return self.api
