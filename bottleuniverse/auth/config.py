from functools import lru_cache
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    jwt_secret: str = Field(default="development-secret-change-me-32-bytes")
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    public_app_url: str = "http://localhost:8000"

    email_backend: str = "console"
    email_from: str = "no-reply@bottle-universe.local"
    smtp_host: Optional[str] = None
    smtp_port: int = 587
    smtp_username: Optional[str] = None
    smtp_password: Optional[str] = None
    smtp_starttls: bool = True

    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None
    kakao_client_id: Optional[str] = None
    kakao_client_secret: Optional[str] = None

    def assert_safe(self) -> None:
        if self.app_env == "production" and len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must contain at least 32 characters in production")


@lru_cache
def get_auth_settings() -> AuthSettings:
    settings = AuthSettings()
    settings.assert_safe()
    return settings
