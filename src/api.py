import yaml
import shioaji as sj
import logging
from pathlib import Path
from typing import Dict, Any

logger = logging.getLogger(__name__)


class ConfigLoader:
    """Loads and manages application configuration."""
    
    @staticmethod
    def load_yaml(path: Path) -> Dict[str, Any]:
        """Load configuration from YAML file.
        
        Parameters
        ----------
        path : Path
            Path to YAML file.
            
        Returns
        -------
        Dict[str, Any]
            Configuration dictionary.
        """
        try:
            with path.open("r", encoding="utf-8") as file:
                return yaml.load(file, yaml.SafeLoader)
        except Exception as e:
            raise RuntimeError(f"Failed to load config from {path}: {e}")
    
    @staticmethod
    def get_api_key(config_path: Path, key_name: str = "SecondKey") -> Dict[str, str]:
        """Get API key configuration.
        
        Parameters
        ----------
        config_path : Path
            Path to API key configuration file.
        key_name : str
            Name of the key configuration section.
            
        Returns
        -------
        Dict[str, str]
            API key configuration.
        """
        config = ConfigLoader.load_yaml(config_path)
        if key_name not in config:
            raise ValueError(f"Key configuration '{key_name}' not found in {config_path}")
        return config[key_name]
    

class ApiManager:
    def __init__(self):
        """Initialize API Manager."""
        self.api: sj.Shioaji = None
        self.config_loader = ConfigLoader()
        self.account = None
        self.usage = None
        self.is_logged_in = False

    def login(self, key_path: Path, key_name: str = "SecondKey") -> None:
        """Login to Shioaji API using credentials from config file."""
        if self.is_logged_in:
            logger.debug("Already logged in to Shioaji API.")
            return self.api
        # Get API credentials
        key = self.config_loader.get_api_key(key_path, key_name)

        self.api = sj.Shioaji()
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

    def logout(self) -> None:
        """Logout from Shioaji API."""
        if self.api and self.is_logged_in:
            usage = self.api.usage()
            consumed_mb = usage.bytes / 1024 / 1024 - self.usage.bytes / 1024 / 1024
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

    def get_api(self) -> sj.Shioaji:
        """Get the Shioaji API instance, ensuring login if not already done."""
        return self.api
