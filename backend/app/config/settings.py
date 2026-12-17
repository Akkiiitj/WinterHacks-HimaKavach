from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    app_env: str = "local"
    app_version: str = "1.1.0"
    schema_version: str = "1.1.0"

    # Tavily ONLY — no silent fallback provider
    tavily_api_key: str = ""
    tavily_timeout_seconds: float = 6.0

    # Optional LLM — strictly barriered (query planning + cited explanation only)
    enable_llm_query_planner: bool = False
    enable_bedrock_explainer: bool = False
    aws_region: str = "ap-south-1"
    bedrock_model_id: str = "anthropic.claude-3-5-haiku-20241022-v1:0"

    # Persistence
    storage_backend: str = "sqlite"
    sqlite_db_path: str = "./winterguard.db"
    dynamodb_table_name: str = "winterguard_investigations"

    # Collector & fetch safety bounds
    collector_timeout_seconds: float = 5.0
    max_fetch_bytes: int = 2_097_152  # 2 MB (covers full WordPress/Elementor /donate pages)
    max_pages_per_domain: int = 8
    max_upload_bytes: int = 5 * 1024 * 1024  # 5 MB
    max_image_dimension: int = 4096

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
