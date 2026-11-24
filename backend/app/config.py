from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Backend settings, read from environment variables or backend/.env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    firebase_project_id: str = "tin-automation-01"
    # Origins allowed to call the API from a browser (comma-separated in .env).
    cors_origins: str = (
        "http://localhost:5174,"
        "https://tin-automation-01.web.app,"
        "https://tin-automation-01.firebaseapp.com"
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
