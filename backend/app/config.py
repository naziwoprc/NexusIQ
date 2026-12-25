"""Application settings (environment driven)."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "NexusIQ"
    environment: str = "development"

    # Development defaults match .env.example (docker compose publishes postgres on localhost).
    # Override with DATABASE_URL / READONLY_DATABASE_URL for any other setup.
    # Owner connection: used for schema creation, seeding and copilot run logs.
    database_url: str = "postgresql+psycopg://nexus:nexus_dev_password@localhost:5432/nexusiq"
    # Read-only connection: the ONLY connection the SQL tools ever use.
    readonly_database_url: str = (
        "postgresql+psycopg://nexus_readonly:nexus_ro_password@localhost:5432/nexusiq"
    )

    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # SQL guard limits
    sql_statement_timeout_ms: int = 3000
    sql_max_rows: int = 500

    auto_seed: bool = False

    # LLM (any OpenAI-compatible endpoint). When empty the deterministic offline engine is used.
    llm_api_key: str | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    # Optional routing header sent with every LLM request (e.g. NanoGPT "X-Provider: coralbricks-standard").
    llm_x_provider: str | None = None
    llm_temperature: float = 0.0
    llm_timeout_seconds: float = 45.0
    llm_input_cost_per_million: float = 0.15
    llm_output_cost_per_million: float = 0.60

    max_history_messages: int = 8

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key and self.llm_api_key.strip())

    @property
    def llm_api_root(self) -> str:
        """Base URL for the OpenAI-compatible client.

        Accepts either a root (``.../api/v1``) or a full chat-completions URL
        (``.../api/v1/chat/completions``) — the client appends ``/chat/completions`` itself.
        """
        root = (self.llm_base_url or "").strip().rstrip("/")
        suffix = "/chat/completions"
        if root.endswith(suffix):
            root = root[: -len(suffix)]
        return root


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
