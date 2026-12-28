from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LIFE_OS_", env_file=str(ROOT / ".env"), extra="ignore")

    db_url: str = "sqlite:///./data/life_os.db"
    api_token: str | None = None
    bind_host: str = "127.0.0.1"
    bind_port: int = 8000
    timezone: str = "Europe/London"
    upload_dir: Path = Path("data/uploads")
    max_upload_bytes: int = 80 * 1024 * 1024
    raw_activity_retention_days: int = 45
    activity_sample_seconds: int = 15
    adguard_base_url: str | None = None
    adguard_username: str | None = None
    adguard_password: str | None = None

    # Optional provider-neutral chat-completions adapter. Leave blank for
    # deterministic/extractive academic mode.
    ai_base_url: str | None = None
    ai_api_key: str | None = None
    ai_model: str | None = None
    ai_timeout_seconds: float = 60.0
    # Optional small model for understanding requests; falls back to ai_model.
    ai_fast_model: str | None = None
    # Optional embeddings endpoint, e.g. Ollama at http://127.0.0.1:11434/v1.
    embed_base_url: str | None = None
    embed_model: str | None = None

    # Extra hostnames allowed to reach the API, comma separated (remote access only).
    allowed_hosts: str = ""
    background_jobs: bool = True
    ocr_max_pages: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
