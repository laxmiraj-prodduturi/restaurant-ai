"""Application settings, loaded from environment variables and `.env`."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["dev", "test", "prod"] = "dev"
    app_name: str = "restaurant_ai"
    log_level: str = "INFO"

    # --- LLM ---------------------------------------------------------------
    google_api_key: str | None = None
    gemini_api_key: str | None = None  # accepted as an alias of GOOGLE_API_KEY
    gemini_model: str = "gemini-3.5-flash"
    judge_model: str = "gemini-3.5-flash"
    planner: Literal["builtin", "plan_react", "none"] = "builtin"  # plan_react breaks tool calling on Gemini 3.x thinking models

    # --- Storage -----------------------------------------------------------
    database_url: str = f"sqlite:///{BACKEND_DIR / 'data' / 'restaurant.db'}"

    # --- Auth --------------------------------------------------------------
    jwt_secret: str = Field(default="change-me-in-dotenv-please-32-bytes-min", min_length=32)
    jwt_ttl_minutes: int = 60
    seed_demo_users: bool = True
    demo_password: str = "Demo@12345"

    # --- Web ---------------------------------------------------------------
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    chat_rate_limit_per_minute: int = 20

    # --- Guardrails --------------------------------------------------------
    max_prompt_chars: int = 2000
    injection_block_threshold: float = 0.6

    # --- Observability -----------------------------------------------------
    splunk_hec_url: str | None = None
    splunk_hec_token: str | None = None
    splunk_index: str | None = None
    splunk_verify_tls: bool = True
    arize_space_id: str | None = None
    arize_api_key: str | None = None
    arize_project_name: str = "restaurant-ai"

    # --- Domain limits -----------------------------------------------------
    max_qty_per_line: int = 20
    low_stock_threshold: int = 5

    @model_validator(mode="after")
    def _export_llm_key(self) -> "Settings":
        # google-genai / ADK read GOOGLE_API_KEY from the process environment.
        key = self.google_api_key or self.gemini_api_key
        if key:
            self.google_api_key = key
            os.environ.setdefault("GOOGLE_API_KEY", key)
            os.environ.setdefault("GOOGLE_GENAI_USE_ENTERPRISE", "FALSE")
        if self.env == "prod" and self.jwt_secret.startswith("change-me"):
            raise ValueError("JWT_SECRET must be set in production")
        return self

    @property
    def llm_configured(self) -> bool:
        return bool(self.google_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
