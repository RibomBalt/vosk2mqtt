from .model import AppConfig
from dotenv import load_dotenv
import yaml
from pathlib import Path
import os
from functools import lru_cache

load_dotenv()  # Load environment variables from .env file


@lru_cache(maxsize=1)
def load_config(config_path: str = "config.yml") -> AppConfig:
    """
    Load the application configuration from a YAML file.

    Args:
        config_path (str): Path to the YAML configuration file.
    """
    if not Path(config_path).exists():
        raise FileNotFoundError(f"Configuration file '{config_path}' not found.")

    with open(config_path, "r", encoding="utf-8") as f:
        yaml_str = f.read()
    yaml_str_vars = os.path.expandvars(yaml_str)  # Expand environment variables
    config_data = yaml.safe_load(yaml_str_vars)
    return AppConfig(**config_data)


APP_CONFIG = load_config()  # Load the configuration at module import time
