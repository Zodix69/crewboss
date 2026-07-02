"""Environment and client-config loading."""

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")


def env(name: str, default: str = "") -> str:
    value = os.getenv(name, default).strip()
    # Treat untouched .env.example placeholders as unset.
    if value.startswith("your_") and value.endswith("_here"):
        return default
    return value


@lru_cache(maxsize=1)
def client_config() -> dict:
    with open(ROOT / "client_config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)
