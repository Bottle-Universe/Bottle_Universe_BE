from functools import lru_cache
from typing import Literal, Optional
from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


DEVELOPMENT_JWT_SECRET = "development-secret-change-me-32-bytes"
DEVELOPMENT_REDIRECT_URIS = {
    "google": ["http://localhost:8000/docs", "http://localhost:8081/oauth/google/callback"],
    "kakao": ["http://localhost:8000/docs", "http://localhost:8081/oauth/kakao/callback"],
}


def _validate_web_url(value: str, production: bool, origin_only: bool = False) -> None:
    if "*" in value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("URLs must not contain wildcards, whitespace, or control characters")
    parsed = urlsplit(value)
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("Invalid URL port") from exc
    if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("URL must have a host and no credentials or fragment")
    if parsed.scheme != "https":
        if production or parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("HTTPS is required except for development loopback URLs")
    if origin_only and (parsed.path or parsed.query):
        raise ValueError("CORS origins must not include a path or query")


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "staging", "production"] = "development"
    jwt_secret: str = Field(default=DEVELOPMENT_JWT_SECRET)
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    public_app_url: str = "http://localhost:8000"
    email_verification_url: str = "bottleuniverse://verify"
    google_redirect_uris: Optional[list[str]] = None
    kakao_redirect_uris: Optional[list[str]] = None
    cors_allowed_origins: Optional[list[str]] = None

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
    kakao_admin_key: Optional[str] = None

    apple_client_id: Optional[str] = None
    apple_team_id: Optional[str] = None
    apple_key_id: Optional[str] = None
    apple_private_key: Optional[str] = None

    def apple_private_key_pem(self) -> Optional[str]:
        if not self.apple_private_key:
            return None
        return self.apple_private_key.replace("\\n", "\n").strip()

    def apple_configured(self) -> bool:
        return bool(self.apple_client_id and self.apple_team_id and self.apple_key_id and self.apple_private_key_pem())

    def redirect_uris_for(self, provider: str) -> list[str]:
        configured = self.google_redirect_uris if provider == "google" else self.kakao_redirect_uris
        if configured is not None:
            return configured
        return DEVELOPMENT_REDIRECT_URIS[provider] if self.app_env == "development" else []

    def allowed_cors_origins(self) -> list[str]:
        if self.cors_allowed_origins is not None:
            return self.cors_allowed_origins
        return ["http://localhost:8081"] if self.app_env == "development" else []

    def assert_safe(self) -> None:
        production = self.app_env == "production"
        if production and (len(self.jwt_secret) < 32 or self.jwt_secret == DEVELOPMENT_JWT_SECRET):
            raise RuntimeError("JWT_SECRET must be a non-development secret of at least 32 characters")
        for provider, client_id in (("google", self.google_client_id), ("kakao", self.kakao_client_id)):
            uris = self.redirect_uris_for(provider)
            if production and client_id and not uris:
                raise RuntimeError(f"{provider.upper()}_REDIRECT_URIS is required for the configured provider")
            for uri in uris:
                _validate_web_url(uri, production)
        for origin in self.allowed_cors_origins():
            _validate_web_url(origin, production, origin_only=True)
        if self.email_verification_url != "bottleuniverse://verify" or self.app_env != "development":
            _validate_web_url(self.email_verification_url, production)
        if urlsplit(self.email_verification_url).query:
            raise ValueError("EMAIL_VERIFICATION_URL must not include a query")
        if production and (self.email_backend != "smtp" or not self.smtp_host):
            raise RuntimeError("Production email verification requires EMAIL_BACKEND=smtp and SMTP_HOST")
        apple_fields = (self.apple_client_id, self.apple_team_id, self.apple_key_id, self.apple_private_key_pem())
        if production and any(apple_fields):
            if not all(apple_fields):
                raise RuntimeError(
                    "APPLE_CLIENT_ID, APPLE_TEAM_ID, APPLE_KEY_ID, and APPLE_PRIVATE_KEY must all be configured together"
                )
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec

            try:
                key = serialization.load_pem_private_key(
                    (self.apple_private_key_pem() or "").encode("utf-8"),
                    password=None,
                )
            except (ValueError, TypeError) as exc:
                raise RuntimeError("APPLE_PRIVATE_KEY must be a valid PEM-encoded EC private key") from exc
            if not isinstance(key, ec.EllipticCurvePrivateKey):
                raise RuntimeError("APPLE_PRIVATE_KEY must be an EC private key for ES256 signing")


@lru_cache
def get_auth_settings() -> AuthSettings:
    settings = AuthSettings()
    settings.assert_safe()
    return settings
