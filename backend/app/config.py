from functools import lru_cache

from pydantic import SecretStr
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

    # WhatsApp Cloud API (Meta). Leave empty until the Meta app is set up.
    whatsapp_verify_token: SecretStr = SecretStr("")  # you choose this; Meta echoes it back
    whatsapp_app_secret: SecretStr = SecretStr("")  # Meta app secret, signs every webhook call
    whatsapp_access_token: SecretStr = SecretStr("")
    whatsapp_phone_number_id: str = ""
    whatsapp_graph_version: str = "v21.0"

    # Claude API, used for document extraction.
    anthropic_api_key: SecretStr = SecretStr("")

    # Google Drive filing. Off until Drive credentials are set up (see app/drive/client.py).
    google_drive_enabled: bool = False
    drive_root_folder_id: str = ""  # empty = top of the signed-in user's My Drive

    # Live Google Sheet with one row per registration (same Drive credentials).
    google_sheets_enabled: bool = False

    # Sent to the customer on WhatsApp once documents are verified.
    payment_instructions: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
