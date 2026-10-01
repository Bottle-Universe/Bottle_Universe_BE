from __future__ import annotations

import smtplib
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from bottleuniverse.api import app
from bottleuniverse.database import Base, get_db
from bottleuniverse.auth.providers import SocialProfile
from bottleuniverse.auth.config import AuthSettings, get_auth_settings
from bottleuniverse.auth.models import RefreshSession, SocialAccount, User
from bottleuniverse.auth.service import AuthError, issue_tokens
from bottleuniverse.auth.providers import OAuthExchangeError


engine = create_engine(
    "sqlite+pysqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSession = sessionmaker(bind=engine, expire_on_commit=False)


def override_db():
    with TestingSession() as session:
        yield session


app.dependency_overrides[get_db] = override_db


def setup_function():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    settings = AuthSettings(_env_file=None, app_env="development", email_backend="console",
                            email_verification_url="bottleuniverse://verify",
                            google_redirect_uris=None, kakao_redirect_uris=None, cors_allowed_origins=None)
    app.dependency_overrides[get_auth_settings] = lambda: settings


def teardown_function():
    app.dependency_overrides.pop(get_auth_settings, None)


def test_email_signup_verify_login_refresh_and_logout(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr("bottleuniverse.auth.router.send_verification_email", lambda email, token, settings: sent.append(token))

    with TestClient(app) as client:
        signup = client.post("/v1/auth/email/signup", json={
            "email": "Explorer@Example.com",
            "password": "correct-horse-battery-staple",
            "nickname": "BottleExplorer",
            "display_name": "Explorer",
        })
        assert signup.status_code == 202
        assert len(sent) == 1

        blocked = client.post("/v1/auth/email/login", json={
            "email": "explorer@example.com",
            "password": "correct-horse-battery-staple",
        })
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "email_not_verified"

        verified = client.post("/v1/auth/email/verify", json={"token": sent[0]})
        assert verified.status_code == 200
        first = verified.json()
        assert first["user"]["email"] == "explorer@example.com"
        assert first["user"]["nickname"] == "BottleExplorer"
        assert first["user"]["is_email_verified"] is True

        me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {first['access_token']}"})
        assert me.status_code == 200
        assert me.json()["id"] == first["user"]["id"]

        rotated = client.post("/v1/auth/refresh", json={"refresh_token": first["refresh_token"]})
        assert rotated.status_code == 200
        second_refresh = rotated.json()["refresh_token"]
        assert second_refresh != first["refresh_token"]
        assert client.post("/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}).status_code == 401

        assert client.post("/v1/auth/logout", json={"refresh_token": second_refresh}).status_code == 200
        assert client.post("/v1/auth/refresh", json={"refresh_token": second_refresh}).status_code == 401

        login = client.post("/v1/auth/email/login", json={
            "email": "explorer@example.com",
            "password": "correct-horse-battery-staple",
        })
        assert login.status_code == 200


def test_google_signup_is_idempotent(monkeypatch):
    profile = SocialProfile(
        provider="google",
        subject="google-user-1",
        email="social@example.com",
        email_verified=True,
        display_name="Social Explorer",
    )
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_google", lambda *args: profile)

    with TestClient(app) as client:
        first = client.post("/v1/auth/oauth/google", json={
            "code": "code-1",
            "redirect_uri": "http://localhost:8081/oauth/google/callback",
            "nickname": "GoogleFriend",
        })
        second = client.post("/v1/auth/oauth/google", json={
            "code": "code-2", "redirect_uri": "http://localhost:8081/oauth/google/callback",
        })
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json()["user"]["id"] == second.json()["user"]["id"]
        assert first.json()["user"]["nickname"] == "GoogleFriend"
        with TestingSession() as db:
            assert db.query(User).count() == 1


def test_kakao_signup_without_email(monkeypatch):
    profile = SocialProfile(
        provider="kakao",
        subject="kakao-user-1",
        email=None,
        email_verified=False,
        display_name="Kakao Explorer",
    )
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_kakao", lambda *args: profile)

    with TestClient(app) as client:
        missing = client.post("/v1/auth/oauth/kakao", json={
            "code": "code-without-nickname",
            "redirect_uri": "http://localhost:8081/oauth/kakao/callback",
        })
        assert missing.status_code == 422
        assert missing.json()["error"]["code"] == "nickname_required"

        response = client.post("/v1/auth/oauth/kakao", json={
            "code": "code-1",
            "redirect_uri": "http://localhost:8081/oauth/kakao/callback",
            "nickname": "Kakao_친구",
        })
        assert response.status_code == 200
        assert response.json()["user"]["email"] is None
        assert response.json()["user"]["display_name"] == "Kakao Explorer"
        assert response.json()["user"]["nickname"] == "Kakao_친구"


def test_nickname_is_unique_after_normalization(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr("bottleuniverse.auth.router.send_verification_email", lambda email, token, settings: sent.append(token))
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_kakao", lambda *args: SocialProfile(
        provider="kakao",
        subject="nickname-conflict-user",
        email=None,
        email_verified=False,
        display_name="Nickname Conflict",
    ))

    with TestClient(app) as client:
        first = client.post("/v1/auth/email/signup", json={
            "email": "first@example.com",
            "password": "correct-horse-battery-staple",
            "nickname": "Universe_1",
        })
        assert first.status_code == 202

        duplicate = client.post("/v1/auth/email/signup", json={
            "email": "second@example.com",
            "password": "correct-horse-battery-staple",
            "nickname": "universe_1",
        })
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "nickname_already_taken"

        social_duplicate = client.post("/v1/auth/oauth/kakao", json={
            "code": "social-code",
            "redirect_uri": "http://localhost:8081/oauth/kakao/callback",
            "nickname": "UNIVERSE_1",
        })
        assert social_duplicate.status_code == 409
        assert social_duplicate.json()["error"]["code"] == "nickname_already_taken"

        invalid = client.post("/v1/auth/email/signup", json={
            "email": "third@example.com",
            "password": "correct-horse-battery-staple",
            "nickname": "공백 닉네임",
        })
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "invalid_nickname"


def test_existing_social_account_ignores_another_users_nickname(monkeypatch):
    profiles = [
        SocialProfile("google", "first", "first@example.com", True, "First"),
        SocialProfile("google", "second", "second@example.com", True, "Second"),
    ]
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_google", lambda code, *args: profiles[int(code)])
    uri = "http://localhost:8081/oauth/google/callback"
    with TestClient(app) as client:
        first = client.post("/v1/auth/oauth/google", json={"code": "00", "redirect_uri": uri, "nickname": "FirstFriend"}).json()
        client.post("/v1/auth/oauth/google", json={"code": "01", "redirect_uri": uri, "nickname": "TakenNickname"})
        repeated = client.post("/v1/auth/oauth/google", json={"code": "00", "redirect_uri": uri, "nickname": "TakenNickname"})
        assert repeated.status_code == 200
        assert repeated.json()["user"]["id"] == first["user"]["id"]
        assert repeated.json()["user"]["nickname"] == "FirstFriend"
        invalid = client.post("/v1/auth/oauth/google", json={"code": "00", "redirect_uri": uri, "nickname": "x"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "validation_error"


def test_inactive_email_account_cannot_be_linked_to_social_account(monkeypatch):
    monkeypatch.setattr("bottleuniverse.auth.router.send_verification_email", lambda *args: None)
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_google", lambda *args: SocialProfile(
        "google", "new-social-account", "blocked@example.com", True, "Blocked",
    ))
    with TestClient(app) as client:
        client.post("/v1/auth/email/signup", json={
            "email": "blocked@example.com", "password": "long-enough-password", "nickname": "BlockedFriend",
        })
        with TestingSession() as db:
            user = db.query(User).one()
            user.is_active = False
            db.commit()
        response = client.post("/v1/auth/oauth/google", json={
            "code": "new-code", "redirect_uri": "http://localhost:8081/oauth/google/callback",
        })
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "user_unavailable"
        with TestingSession() as db:
            assert db.query(SocialAccount).count() == 0
            assert db.query(RefreshSession).count() == 0
            assert db.query(User).one().is_email_verified is False


def test_inactive_user_is_rejected_by_social_refresh_and_me(monkeypatch):
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_google", lambda *args: SocialProfile(
        "google", "inactive-social-account", "inactive@example.com", True, "Inactive",
    ))
    body = {"code": "test-code", "redirect_uri": "http://localhost:8081/oauth/google/callback"}
    with TestClient(app) as client:
        tokens = client.post("/v1/auth/oauth/google", json={**body, "nickname": "InactiveFriend"}).json()
        with TestingSession() as db:
            user = db.get(User, tokens["user"]["id"])
            user.is_active = False
            db.commit()
            with pytest.raises(AuthError, match="user_unavailable"):
                issue_tokens(db, user, AuthSettings(_env_file=None))
        responses = [
            client.post("/v1/auth/oauth/google", json=body),
            client.post("/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}),
            client.get("/v1/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}),
        ]
        for response in responses:
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "user_unavailable"
        with TestingSession() as db:
            assert db.query(RefreshSession).count() == 1


@pytest.mark.parametrize("provider", ["google", "kakao"])
@pytest.mark.parametrize("redirect_uri", [
    "https://untrusted.example/oauth/callback",
    "http://localhost:8081/oauth/other/callback",
    "http://localhost:8081/oauth/{provider}/callback/",
])
def test_redirect_allowlist_rejects_before_provider_call(monkeypatch, provider, redirect_uri):
    def unexpected_call(*args):
        pytest.fail("A rejected redirect URI must not consume the authorization code")
    monkeypatch.setattr(f"bottleuniverse.auth.router.exchange_{provider}", unexpected_call)
    with TestClient(app) as client:
        response = client.post(f"/v1/auth/oauth/{provider}", json={
            "code": "unused-code", "redirect_uri": redirect_uri.format(provider=provider),
        })
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_redirect_uri"


def test_configured_redirect_list_replaces_development_defaults(monkeypatch):
    uri = "https://auth.example.com/oauth/google/callback"
    app.dependency_overrides[get_auth_settings] = lambda: AuthSettings(
        _env_file=None, google_redirect_uris=[uri],
    )
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_google", lambda *args: SocialProfile(
        "google", "allowed-user", None, False, None,
    ))
    with TestClient(app) as client:
        rejected = client.post("/v1/auth/oauth/google", json={
            "code": "unused-code", "redirect_uri": "http://localhost:8000/docs",
        })
        assert rejected.status_code == 400
        allowed = client.post("/v1/auth/oauth/google", json={
            "code": "test-code", "redirect_uri": uri, "nickname": "AllowedFriend",
        })
        assert allowed.status_code == 200


def test_validation_and_provider_errors_do_not_echo_credentials(monkeypatch):
    secret = "do-not-expose-password-token-or-code"
    def failed_exchange(*args):
        raise OAuthExchangeError(secret)
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_google", failed_exchange)
    with TestClient(app) as client:
        validation = client.post("/v1/auth/email/signup", json={
            "email": "not-an-email", "password": secret,
        })
        assert validation.status_code == 422
        assert validation.json()["error"]["code"] == "validation_error"
        assert validation.json()["error"]["fields"]
        assert secret not in validation.text
        provider = client.post("/v1/auth/oauth/google", json={
            "code": secret, "redirect_uri": "http://localhost:8081/oauth/google/callback",
        })
        assert provider.status_code == 401
        assert provider.json()["error"]["code"] == "oauth_exchange_failed"
        assert secret not in provider.text
        missing = client.get("/v1/auth/me")
        assert missing.json()["error"]["code"] == "missing_access_token"
        assert client.get("/does-not-exist").json()["error"]["code"] == "not_found"


def test_development_email_link_completes_verification(capsys):
    with TestClient(app) as client:
        signup = client.post("/v1/auth/email/signup", json={
            "email": "link@example.com", "password": "long-enough-password", "nickname": "LinkFriend",
        })
        assert signup.status_code == 202
        url = capsys.readouterr().out.split("url=")[1].strip()
        assert url.startswith("bottleuniverse://verify?")
        token = parse_qs(urlsplit(url).query)["token"][0]
        verified = client.post("/v1/auth/email/verify", json={"token": token})
        assert verified.status_code == 200
        assert verified.json()["user"]["is_email_verified"] is True
        reused = client.post("/v1/auth/email/verify", json={"token": token})
        assert reused.status_code == 400
        assert reused.json()["error"]["code"] == "invalid_or_expired_verification_token"


def test_email_resend_invalidates_old_link(monkeypatch):
    sent = []
    monkeypatch.setattr("bottleuniverse.auth.router.send_verification_email", lambda email, token, settings: sent.append(token))
    with TestClient(app) as client:
        client.post("/v1/auth/email/signup", json={
            "email": "resend@example.com", "password": "long-enough-password", "nickname": "ResendFriend",
        })
        response = client.post("/v1/auth/email/resend", json={"email": "resend@example.com"})
        assert response.status_code == 202
        assert client.post("/v1/auth/email/verify", json={"token": sent[0]}).status_code == 400
        assert client.post("/v1/auth/email/verify", json={"token": sent[1]}).status_code == 200


def test_smtp_failure_is_recoverable_with_resend(monkeypatch, capsys):
    settings = AuthSettings(_env_file=None, email_backend="smtp", smtp_host="smtp.example.com")
    app.dependency_overrides[get_auth_settings] = lambda: settings
    def unavailable_smtp(*args, **kwargs):
        raise smtplib.SMTPException("sensitive SMTP error")
    monkeypatch.setattr("bottleuniverse.auth.mailer.smtplib.SMTP", unavailable_smtp)
    with TestClient(app) as client:
        body = {"email": "delivery@example.com", "password": "long-enough-password", "nickname": "DeliveryFriend"}
        signup = client.post("/v1/auth/email/signup", json=body)
        assert signup.status_code == 503
        assert signup.json()["error"]["code"] == "email_delivery_failed"
        assert "sensitive" not in signup.text
        settings.email_backend = "console"
        resent = client.post("/v1/auth/email/resend", json={"email": body["email"]})
        assert resent.status_code == 202
        token = parse_qs(urlsplit(capsys.readouterr().out.split("url=")[1].strip()).query)["token"][0]
        assert client.post("/v1/auth/email/verify", json={"token": token}).status_code == 200
