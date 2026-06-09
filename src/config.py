"""Configuration management for stock analyzer."""

import yaml
from pathlib import Path
from typing import Dict, Any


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
