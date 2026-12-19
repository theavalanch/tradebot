from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = f"sqlite:///{(DATA_DIR / 'northstar_saas.db').as_posix()}"
    redis_url: str = ""

    jwt_secret_key: str = "dev-insecure-secret-change-in-production-32chars"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 720
    fernet_keys: str = ""

    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    rate_limit_per_min: int = 120

    allow_live_mt5_execution: bool = False
    mt5_worker_mode: str = "local"
    mt5_instances_dir: str = str(BASE_DIR / "mt5_instances")
    proposal_ttl_minutes: int = 15
    engine_scan_interval_seconds: int = 120

    admin_email: str = "admin@northstar.ai"
    admin_password: str = ""

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


settings = Settings()
