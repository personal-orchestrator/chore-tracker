from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    alexa_skill_id: str
    groq_api_key: SecretStr
    api_token: SecretStr  # Home Assistant's bearer token for /standings and /entries/{id}/reject
    ha_webhook_url: SecretStr | None = None  # Home Assistant's webhook for unusual entries; unset: none are sent
    groq_model: str = "openai/gpt-oss-120b"
    catalogue_path: Path = Path("config/catalogue.yaml")
    kids_path: Path = Path("/secrets/kids.yaml")  # names and birth dates: from the Secret, never from git
    data_dir: Path = Path("/data")
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
