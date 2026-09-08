from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from bottleuniverse.api import app
from bottleuniverse.database import Base, get_db
from bottleuniverse.auth.providers import SocialProfile
from bottleuniverse.auth.models import User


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
        assert blocked.json()["detail"]["code"] == "email_not_verified"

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
            "redirect_uri": "bottle://oauth",
            "nickname": "GoogleFriend",
        })
        second = client.post("/v1/auth/oauth/google", json={"code": "code-2", "redirect_uri": "bottle://oauth"})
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
            "redirect_uri": "bottle://oauth",
        })
        assert missing.status_code == 422
        assert missing.json()["detail"]["code"] == "nickname_required"

        response = client.post("/v1/auth/oauth/kakao", json={
            "code": "code-1",
            "redirect_uri": "bottle://oauth",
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
        assert duplicate.json()["detail"]["code"] == "nickname_already_taken"

        social_duplicate = client.post("/v1/auth/oauth/kakao", json={
            "code": "social-code",
            "redirect_uri": "bottle://oauth",
            "nickname": "UNIVERSE_1",
        })
        assert social_duplicate.status_code == 409
        assert social_duplicate.json()["detail"]["code"] == "nickname_already_taken"

        invalid = client.post("/v1/auth/email/signup", json={
            "email": "third@example.com",
            "password": "correct-horse-battery-staple",
            "nickname": "공백 닉네임",
        })
        assert invalid.status_code == 422
        assert invalid.json()["detail"]["code"] == "invalid_nickname"
