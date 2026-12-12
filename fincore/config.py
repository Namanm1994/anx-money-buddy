"""Runtime configuration.

APP_NAME is the single place the product name lives. Everything else (API title,
MCP server name, UI header via /api/meta) reads it from here, so a rename is one
env var or one default below.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_APP_NAME = "Finance Agent"
PROMPT_VERSION = "2026-12-12.1"  # bump when any LLM prompt changes (cache key, F15)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = DEFAULT_APP_NAME
    deploy_mode: Literal["local", "hosted"] = "local"
    host: str = "127.0.0.1"
    port: int = 8000
    data_dir: Path = Path("data")

    # LLM (P4/P5 parked: provider + model are one config line)
    llm_provider: Literal["fake", "openai_compat"] = "fake"
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_s: float = 30.0

    # Chat caps (D11)
    chat_max_rounds: int = 3
    chat_max_tool_calls: int = 8
    chat_max_llm_calls: int = 6
    chat_max_seconds: float = 45.0
    chat_max_rows: int = 20

    # Hosted protection (D18)
    basic_auth_user: str = ""
    basic_auth_password: str = ""
    rate_limit_per_minute: int = 30
    rate_limit_per_day: int = 2000

    # Gmail (local only)
    gmail_credentials_path: Path = Path("credentials.json")
    gmail_token_path: Path = Path("token.json")

    # Local profile (password helper + own-name redaction); never committed
    profile_path: Path = Path("profile.local.toml")

    # Parsing sandbox (D20/D22): remote = Sandcovery, local-subprocess = isolated local Python process
    # (approved fallback), off = parse in-process (no isolation; dev only).
    sandbox_mode: Literal["remote", "local-subprocess", "off"] = "remote"
    sandcovery_api_key: str = ""
    sandcovery_base_url: str = ""

    max_upload_mb: int = 15

    @property
    def is_hosted(self) -> bool:
        return self.deploy_mode == "hosted"

    @property
    def gmail_enabled(self) -> bool:
        return not self.is_hosted


@lru_cache
def get_settings() -> Settings:
    return Settings()
