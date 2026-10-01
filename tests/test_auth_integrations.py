from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from bottleuniverse.api import app
from bottleuniverse.auth.config import AuthSettings, get_auth_settings
from bottleuniverse.auth.router import router as auth_router
from bottleuniverse.auth.mailer import send_verification_email
from bottleuniverse.auth.providers import exchange_google, exchange_kakao
from bottleuniverse.errors import register_error_handlers


@pytest.mark.parametrize("provider", ["google", "kakao"])
@pytest.mark.parametrize("verifier", [None, "a" * 64])
def test_provider_code_exchange_forwards_pkce_only_when_supplied(monkeypatch, provider, verifier):
    settings = AuthSettings(_env_file=None, google_client_id="test-google", google_client_secret="google-secret",
                            kakao_client_id="test-kakao", kakao_client_secret="kakao-secret")
    sent = []
    def post(url, data, timeout):
        sent.append((url, data))
        return httpx.Response(200, json={"access_token": "provider-test-token"}, request=httpx.Request("POST", url))
    def get(url, headers, timeout):
        assert headers == {"Authorization": "Bearer provider-test-token"}
        profile = {"sub": "google-user", "email": "friend@example.com", "email_verified": True} if provider == "google" else {
            "id": 123, "kakao_account": {"email": "friend@example.com", "is_email_valid": True, "is_email_verified": True},
        }
        return httpx.Response(200, json=profile, request=httpx.Request("GET", url))
    monkeypatch.setattr("bottleuniverse.auth.providers.httpx.post", post)
    monkeypatch.setattr("bottleuniverse.auth.providers.httpx.get", get)
    uri = f"https://auth.example.com/oauth/{provider}/callback"
    profile = (exchange_google if provider == "google" else exchange_kakao)("test-code", uri, verifier, settings)
    assert profile.email_verified is True
    assert sent[0][1]["redirect_uri"] == uri
    assert sent[0][1]["client_secret"] == f"{provider}-secret"
    if verifier:
        assert sent[0][1]["code_verifier"] == verifier
    else:
        assert "code_verifier" not in sent[0][1]


def test_https_verification_email_contains_an_app_link(monkeypatch):
    messages = []
    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def starttls(self):
            pass
        def send_message(self, message):
            messages.append(message)
    monkeypatch.setattr("bottleuniverse.auth.mailer.smtplib.SMTP", FakeSMTP)
    settings = AuthSettings(_env_file=None, email_backend="smtp", smtp_host="smtp.example.com", smtp_username=None,
                            email_verification_url="https://auth.example.com/auth/verify-email")
    send_verification_email("friend@example.com", "test-token-with-+&-characters", settings)
    link = messages[0].get_content().strip().splitlines()[-1]
    assert link.startswith(settings.email_verification_url + "?")
    assert parse_qs(urlsplit(link).query) == {"token": ["test-token-with-+&-characters"]}


def test_cors_allows_expo_web_and_rejects_other_origins():
    settings = AuthSettings(_env_file=None, app_env="development", cors_allowed_origins=["http://localhost:8081"])
    minimal_app = FastAPI()
    register_error_handlers(minimal_app)
    minimal_app.include_router(auth_router)
    minimal_app.dependency_overrides[get_auth_settings] = lambda: settings
    minimal_app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_cors_origins(),
                               allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])
    with TestClient(minimal_app) as client:
        allowed = client.options("/v1/auth/refresh", headers={
            "Origin": "http://localhost:8081", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type,Authorization",
        })
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == "http://localhost:8081"
        denied = client.options("/v1/auth/refresh", headers={
            "Origin": "https://untrusted.example", "Access-Control-Request-Method": "POST",
        })
        assert denied.status_code == 400
        assert "access-control-allow-origin" not in denied.headers
        error = client.get("/v1/auth/me", headers={"Origin": "http://localhost:8081"})
        assert error.headers["access-control-allow-origin"] == "http://localhost:8081"
        assert error.json()["error"]["code"] == "missing_access_token"


@pytest.mark.parametrize("origin", ["http://localhost:8081", "https://untrusted.example"])
def test_unexpected_error_does_not_expose_internal_details(origin):
    minimal_app = FastAPI()
    allowed_origins = ("http://localhost:8081",)
    register_error_handlers(minimal_app, cors_origins=allowed_origins)
    minimal_app.add_middleware(CORSMiddleware, allow_origins=allowed_origins)
    @minimal_app.get("/failure")
    def failure():
        raise RuntimeError("sensitive-internal-detail")
    with TestClient(minimal_app, raise_server_exceptions=False) as client:
        response = client.get("/failure", headers={"Origin": origin})
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_server_error"
        assert "sensitive-internal-detail" not in response.text
        if origin in allowed_origins:
            assert response.headers["access-control-allow-origin"] == origin
            assert "Origin" in response.headers["vary"]
        else:
            assert "access-control-allow-origin" not in response.headers


def test_openapi_describes_the_new_error_envelope():
    response_schema = app.openapi()["paths"]["/v1/auth/oauth/google"]["post"]["responses"]["422"]
    assert response_schema["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorOut")
