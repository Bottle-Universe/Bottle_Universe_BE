import pytest

from bottleuniverse.auth.config import AuthSettings


def production_settings(**overrides):
    values = {
        "app_env": "production", "jwt_secret": "a-production-test-secret-with-32-characters",
        "google_client_id": "google-test-client", "google_client_secret": "test-secret",
        "kakao_client_id": "kakao-test-client", "kakao_client_secret": "test-secret",
        "google_redirect_uris": ["https://auth.example.com/oauth/google/callback"],
        "kakao_redirect_uris": ["https://auth.example.com/oauth/kakao/callback"],
        "cors_allowed_origins": ["https://web.example.com"],
        "email_verification_url": "https://auth.example.com/auth/verify-email",
        "email_backend": "smtp", "smtp_host": "smtp.example.com",
        "apple_client_id": None, "apple_team_id": None, "apple_key_id": None, "apple_private_key": None,
    }
    values.update(overrides)
    return AuthSettings(_env_file=None, **values)


def test_production_configuration_uses_only_explicit_redirects():
    settings = production_settings()
    settings.assert_safe()
    assert "http://localhost:8000/docs" not in settings.redirect_uris_for("google")


def test_explicit_empty_lists_disable_development_defaults():
    settings = AuthSettings(_env_file=None, app_env="development", google_redirect_uris=[],
                            kakao_redirect_uris=[], cors_allowed_origins=[])
    assert settings.redirect_uris_for("google") == []
    assert settings.redirect_uris_for("kakao") == []
    assert settings.allowed_cors_origins() == []


@pytest.mark.parametrize("overrides", [
    {"google_redirect_uris": []},
    {"kakao_redirect_uris": []},
    {"google_redirect_uris": ["http://localhost:8081/oauth/google/callback"]},
    {"cors_allowed_origins": ["*"]},
    {"cors_allowed_origins": ["https://*.example.com"]},
    {"google_redirect_uris": ["https://auth.example.com/oauth/google/ callback"]},
    {"cors_allowed_origins": ["https://web.example.com/path"]},
    {"cors_allowed_origins": ["http://localhost:8081"]},
    {"email_verification_url": "bottleuniverse://verify"},
    {"email_verification_url": "https://auth.example.com/auth/verify-email?token=stored-token"},
    {"email_backend": "console"},
    {"jwt_secret": "development-secret-change-me-32-bytes"},
    {"app_env": "prodution"},
    {"apple_client_id": "com.bottleuniverse.app"},
    {"apple_client_id": "com.bottleuniverse.app", "apple_team_id": "TEAM123456"},
    {"apple_team_id": "TEAM123456", "apple_key_id": "KEY1234567"},
    {
        "apple_client_id": "com.bottleuniverse.app",
        "apple_team_id": "TEAM123456",
        "apple_key_id": "KEY1234567",
        "apple_private_key": "-----BEGIN PRIVATE KEY-----\\nnot-a-valid-key\\n-----END PRIVATE KEY-----",
    },
])
def test_unsafe_production_configuration_is_rejected(overrides):
    with pytest.raises((ValueError, RuntimeError)):
        production_settings(**overrides).assert_safe()


def test_complete_apple_configuration_is_accepted_in_production():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    ec_pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    settings = production_settings(
        apple_client_id="com.bottleuniverse.app",
        apple_team_id="TEAM123456",
        apple_key_id="KEY1234567",
        apple_private_key=ec_pem.replace("\n", "\\n"),
    )
    settings.assert_safe()
    assert settings.apple_configured() is True
    assert "\n" in (settings.apple_private_key_pem() or "")


def test_allowlist_environment_variables_are_json_arrays(monkeypatch):
    monkeypatch.setenv("GOOGLE_REDIRECT_URIS", '["https://auth.example.com/oauth/google/callback"]')
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", '["http://localhost:8081"]')
    settings = AuthSettings(_env_file=None)
    assert settings.google_redirect_uris == ["https://auth.example.com/oauth/google/callback"]
    assert settings.cors_allowed_origins == ["http://localhost:8081"]
