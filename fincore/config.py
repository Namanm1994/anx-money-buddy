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

DEFAULT_APP_NAME = "anx-money-buddy"
PROMPT_VERSION = "2026-12-12.2"  # bump when any LLM prompt changes (cache key, F15)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = DEFAULT_APP_NAME
    deploy_mode: Literal["local", "hosted"] = "local"
    host: str = "127.0.0.1"
    port: int = 8000
    data_dir: Path = Path("data")

    # LLM (P4/P5 parked: provider + model are one config line)
    llm_provider: Literal["fake", "openai_compat", "pool"] = "fake"
    # D23: provider pool. JSON list of routes; each names the env var holding its key (keys never in this value).
    llm_routes: str = ""
    llm_switch_at: float = 0.8
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_s: float = 30.0
    # OpenRouter only: route to zero-data-retention endpoints that don't collect prompts. Fails closed: if a
    # model has no such endpoint the call errors (or the pool moves to the next route); it never retries without.
    llm_openrouter_zdr: bool = True

    # Chat caps (D11)
    chat_max_rounds: int = 3
    chat_max_tool_calls: int = 8
    chat_max_llm_calls: int = 6
    chat_max_seconds: float = 45.0
    chat_max_rows: int = 20
    chat_max_input_chars: int = 500  # input guard: longer chat messages are refused before any LLM call

    # Hosted protection (D18)
    basic_auth_user: str = ""
    basic_auth_password: str = ""
    rate_limit_per_minute: int = 30      # LLM runs per session cookie per minute
    rate_limit_per_day: int = 2000       # LLM runs site-wide per day
    rate_limit_per_ip_minute: int = 60   # per client IP per minute (catches clients that drop the cookie)
    rate_limit_per_ip_day: int = 300     # per client IP per day (one script can't burn the site budget)
    # Proxies whose X-Forwarded-For is believed (comma list of IPs/CIDRs). Anything else is the client.
    trusted_proxies: str = "127.0.0.1,::1"

    # Gmail (local only)
    gmail_credentials_path: Path = Path("credentials.json")
    gmail_token_path: Path = Path("token.json")

    # Local profile (password helper + own-name redaction); never committed
    profile_path: Path = Path("profile.local.toml")

    # Parsing sandbox (D20/D22): remote = Sandcovery, local-subprocess = isolated local Python process
    # (approved fallback), off = parse in-process (no isolation; dev only).
    sandbox_mode: Literal["remote", "local-subprocess", "off"] = "local-subprocess"  # D22 tripwire, Dec 12
    sandbox_fallback: Literal["none", "local-subprocess"] = "none"  # remote only: used if Sandcovery is unavailable
    sandcovery_api_key: str = ""
    sandcovery_base_url: str = "https://www.sandcovery.com/api/v1"
    sandcovery_template_id: str = ""          # worker image template (tpl_...); unset = bootstrap from slug
    sandcovery_slug: str = "sandcovery/2x4:cheapest"
    sandcovery_ttl_s: int = 180

    max_upload_mb: int = 15

    # OCR fallback for scanned pages (fincore/ocr.py). Images never leave this machine:
    # rapidocr runs in the sandbox; ollama must be a loopback URL (a local vision model).
    ocr_mode: Literal["auto", "rapidocr", "ollama", "off"] = "auto"
    ocr_vlm_url: str = "http://127.0.0.1:11434"
    ocr_vlm_model: str = "qwen3-vl:2b"

    # Remote MCP over HTTP (R-A3 parked): on locally (127.0.0.1 only), off on hosted unless set explicitly.
    mcp_http: bool | None = None

    @property
    def is_hosted(self) -> bool:
        return self.deploy_mode == "hosted"

    @property
    def mcp_http_enabled(self) -> bool:
        return (not self.is_hosted) if self.mcp_http is None else self.mcp_http

    @property
    def gmail_enabled(self) -> bool:
        return not self.is_hosted


@lru_cache
def get_settings() -> Settings:
    return Settings()
