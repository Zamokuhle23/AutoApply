from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]
_DATA_DIR = BASE_DIR / "data"


class Settings(BaseSettings):
    """Runtime configuration. All values can be overridden via .env."""

    model_config = SettingsConfigDict(
        env_prefix="AUTOAPPLY_",
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AutoApply"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"

    data_dir: Path = _DATA_DIR
    database_url: str = f"sqlite:///{(_DATA_DIR / 'autoapply.db').as_posix()}"
    secrets_file: Path = _DATA_DIR / "secrets.json"

    allow_remote_ai: bool = True
    local_only: bool = False
    enable_scheduler: bool = True
    max_upload_mb: int = 10

    discovery_min_interval: float = 1.0
    discovery_jitter: float = 0.4
    discovery_max_requests_per_domain: int = 30
    discovery_resolve_limit: int = 10
    enable_route_resolution: bool = True
    jobs_csv_path: Path | None = None

    frontend_dist: Path = BASE_DIR / "app" / "frontend" / "dist"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def browser_profiles_dir(self) -> Path:
        return self.data_dir / "browser_profiles"

    @property
    def screenshots_dir(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def jobs_csv_file(self) -> Path:
        return self.jobs_csv_path or (self.exports_dir / "jobs.csv")

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.uploads_dir,
            self.documents_dir,
            self.exports_dir,
            self.browser_profiles_dir,
            self.screenshots_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
