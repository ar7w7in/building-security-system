from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://buzzer:buzzer@localhost:5432/buzzer"
    twilio_account_sid: str = Field(default="", repr=False)
    twilio_auth_token: str = ""
    public_base_url: str = "http://localhost:8000"
    validate_twilio_signatures: bool = True
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    mqtt_enabled: bool = True
    admin_api_key: str = Field(default="", repr=False)
    seed_demo_data: bool = False

    @field_validator("public_base_url")
    @classmethod
    def normalize_base_url(cls, value: str) -> str:
        return value.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
