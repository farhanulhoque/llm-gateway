"""Environment-driven settings.

Rule of thumb used across the project:
  * environment variables (this file)  -> secrets, URLs, tunables that differ per environment
  * config/gateway.yaml (app/config.py) -> topology: providers, routes, pricing

Every field can be overridden with an env var named GATEWAY_<FIELD_NAME>.
"""
from __future__ import annotations

from functools import lru_cache

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Load .env into os.environ so that *non*-GATEWAY_ variables (OPENAI_API_KEY,
# GROQ_API_KEY, ...) referenced from gateway.yaml are visible too.
load_dotenv(override=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GATEWAY_", extra="ignore")

    # --- server -----------------------------------------------------------
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    log_json: bool = False
    config_path: str = "config/gateway.yaml"

    # --- state ------------------------------------------------------------
    database_url: str = "sqlite+aiosqlite:///./gateway.db"
    # Empty -> in-process memory backends (single instance, zero infra).
    redis_url: str = ""

    # --- auth -------------------------------------------------------------
    admin_key: str = "admin-dev-local"
    # If set, a team + key with this secret are created at startup so the
    # gateway is usable immediately. Leave empty in real deployments.
    bootstrap_key: str = "sk-gw-dev-local"
    bootstrap_team: str = "default"
    auth_cache_ttl_seconds: float = 30.0

    # --- timeouts ---------------------------------------------------------
    connect_timeout_seconds: float = 5.0
    request_timeout_seconds: float = 120.0          # per attempt, non-streaming
    stream_first_chunk_timeout_seconds: float = 30.0
    stream_idle_timeout_seconds: float = 60.0       # max silence between chunks
    total_deadline_seconds: float = 300.0           # across all failover attempts

    # --- circuit breaker --------------------------------------------------
    breaker_failure_threshold: int = 5
    breaker_open_seconds: float = 30.0

    # --- rate limiting ----------------------------------------------------
    # Used when a team has no explicit rpm. 0 disables the default limit.
    default_team_rpm: int = 600

    # --- cache ------------------------------------------------------------
    cache_enabled: bool = True
    cache_ttl_seconds: int = 3600
    cache_scope: str = "team"                       # "team" | "global"
    cache_max_temperature: float = 2.0              # requests above this are never cached
    semantic_cache_enabled: bool = False
    semantic_embedder: str = "hash"                 # "hash" | "provider"
    semantic_embedding_model: str = "embed"         # route name, when embedder=provider
    semantic_threshold: float = 0.80
    semantic_top_k: int = 3
    semantic_judge_model: str = ""                  # route name; empty = no LLM judge
    semantic_max_chars: int = 2000
    semantic_max_entries_per_namespace: int = 2000
    semantic_max_namespaces: int = 5000

    # --- usage log --------------------------------------------------------
    usage_flush_interval_seconds: float = 0.5
    usage_queue_size: int = 10000

    # --- tracing ----------------------------------------------------------
    otel_enabled: bool = False
    otel_service_name: str = "llm-gateway"

    @property
    def using_default_credentials(self) -> bool:
        return self.admin_key == "admin-dev-local" or self.bootstrap_key == "sk-gw-dev-local"


@lru_cache
def get_settings() -> Settings:
    return Settings()
