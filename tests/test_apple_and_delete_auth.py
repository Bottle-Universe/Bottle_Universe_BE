from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from bottleuniverse.api import app
from bottleuniverse.auth.config import AuthSettings, get_auth_settings
from bottleuniverse.auth.models import EmailVerification, RefreshSession, SocialAccount, User
from bottleuniverse.auth.providers import (
    APPLE_ISSUER,
    OAuthExchangeError,
    ProviderRevokeError,
    SocialProfile,
    apple_client_secret,
    exchange_apple_code,
    revoke_apple_token,
    unlink_kakao_user,
    verify_apple_identity_token,
)
from bottleuniverse.auth.security import access_token, normalize_nickname
from bottleuniverse.database import Base, get_db
from bottleuniverse.personal.models import ScanHistory, UserProduct
from bottleuniverse.reviews.models import FlavorObservation, ProductReview

_RSA_PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_RSA_PUBLIC = _RSA_PRIVATE.public_key()
_EC_PRIVATE = ec.generate_private_key(ec.SECP256R1())
_EC_PUBLIC = _EC_PRIVATE.public_key()
_EC_PRIVATE_PEM = _EC_PRIVATE.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode("utf-8")


def _apple_settings(**overrides) -> AuthSettings:
    values = {
        "app_env": "development",
        "email_backend": "console",
        "email_verification_url": "bottleuniverse://verify",
        "google_redirect_uris": None,
        "kakao_redirect_uris": None,
        "cors_allowed_origins": None,
        "apple_client_id": "com.bottleuniverse.app",
        "apple_team_id": "TEAM123456",
        "apple_key_id": "KEY1234567",
        "apple_private_key": _EC_PRIVATE_PEM.replace("\n", "\\n"),
    }
    values.update(overrides)
    return AuthSettings(_env_file=None, **values)


def _make_apple_id_token(
    *,
    sub: str = "apple-sub-001",
    aud: str = "com.bottleuniverse.app",
    iss: str = APPLE_ISSUER,
    raw_nonce: str | None = "raw-nonce-xyz",
    email: str | None = "hidden@privaterelay.appleid.com",
    email_verified: bool | str | None = "true",
    exp_delta: timedelta = timedelta(minutes=10),
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "iat": now,
        "exp": now + exp_delta,
    }
    if raw_nonce is not None:
        payload["nonce"] = hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()
    if email is not None:
        payload["email"] = email
    if email_verified is not None:
        payload["email_verified"] = email_verified
    return jwt.encode(payload, _RSA_PRIVATE, algorithm="RS256", headers={"kid": "apple-test-kid"})


@pytest.fixture
def auth_env():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    settings = _apple_settings()

    def override_db():
        with TestingSession() as session:
            yield session

    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_auth_settings] = lambda: settings
    try:
        yield TestingSession, settings
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)
        engine.dispose()


# ---------------------------------------------------------------------------
# Apple identity token & client secret unit tests
# ---------------------------------------------------------------------------


def test_verify_apple_identity_token_valid_private_relay_and_no_email(monkeypatch):
    settings = _apple_settings()
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)

    token = _make_apple_id_token(
        sub="001234.abcdef.5678",
        raw_nonce="client-raw-nonce",
        email="abc123@privaterelay.appleid.com",
        email_verified="true",
    )
    profile = verify_apple_identity_token(token, "client-raw-nonce", "  Min Gyu  ", settings)
    assert profile.provider == "apple"
    assert profile.subject == "001234.abcdef.5678"
    assert profile.email == "abc123@privaterelay.appleid.com"
    assert profile.email_verified is True
    assert profile.display_name == "Min Gyu"

    no_email_token = _make_apple_id_token(
        sub="001234.noemail",
        raw_nonce="nonce-2",
        email=None,
        email_verified=None,
    )
    no_email_profile = verify_apple_identity_token(no_email_token, "nonce-2", None, settings)
    assert no_email_profile.email is None
    assert no_email_profile.email_verified is False
    assert no_email_profile.display_name is None


@pytest.mark.parametrize(
    "token_kwargs,raw_nonce",
    [
        ({"iss": "https://evil.example.com"}, "raw-nonce-xyz"),
        ({"aud": "com.other.app"}, "raw-nonce-xyz"),
        ({"exp_delta": timedelta(minutes=-5)}, "raw-nonce-xyz"),
        ({"raw_nonce": "different-nonce"}, "raw-nonce-xyz"),
        ({"raw_nonce": None}, "raw-nonce-xyz"),
        ({"sub": ""}, "raw-nonce-xyz"),
    ],
)
def test_verify_apple_identity_token_rejects_invalid_claims(monkeypatch, token_kwargs, raw_nonce):
    settings = _apple_settings()
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)
    token = _make_apple_id_token(**token_kwargs)
    with pytest.raises(OAuthExchangeError):
        verify_apple_identity_token(token, raw_nonce, None, settings)


def test_apple_client_secret_generates_valid_es256_jwt():
    settings = _apple_settings()
    secret_jwt = apple_client_secret(settings)
    header = jwt.get_unverified_header(secret_jwt)
    assert header["alg"] == "ES256"
    assert header["kid"] == "KEY1234567"

    decoded = jwt.decode(
        secret_jwt,
        _EC_PUBLIC,
        algorithms=["ES256"],
        audience=APPLE_ISSUER,
        issuer="TEAM123456",
    )
    assert decoded["sub"] == "com.bottleuniverse.app"
    assert decoded["exp"] - decoded["iat"] == 300


def test_apple_client_secret_requires_all_credentials():
    incomplete = _apple_settings(apple_private_key=None)
    with pytest.raises(OAuthExchangeError):
        apple_client_secret(incomplete)


def test_exchange_apple_code_and_revoke_and_kakao_unlink(monkeypatch):
    settings = _apple_settings(kakao_admin_key="kakao-admin-secret")
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)
    captured: list[tuple[str, dict, dict | None]] = []
    exchanged_id_token = _make_apple_id_token(sub="apple-sub-123", raw_nonce=None)

    def fake_post(url, data=None, headers=None, timeout=10):
        captured.append((url, dict(data or {}), dict(headers or {}) if headers else None))
        if url.endswith("/auth/token"):
            return httpx.Response(
                200,
                json={"access_token": "apple-at", "refresh_token": "apple-rt-123", "id_token": exchanged_id_token},
                request=httpx.Request("POST", url),
            )
        return httpx.Response(200, text="", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)

    rt = exchange_apple_code("apple-auth-code", "apple-sub-123", settings)
    assert rt == "apple-rt-123"
    assert captured[0][0] == "https://appleid.apple.com/auth/token"
    assert captured[0][1]["code"] == "apple-auth-code"
    assert captured[0][1]["client_id"] == "com.bottleuniverse.app"
    assert captured[0][1]["grant_type"] == "authorization_code"

    # Rejects when authorization_code belongs to a different Apple sub than identity_token
    with pytest.raises(OAuthExchangeError):
        exchange_apple_code("apple-auth-code", "different-apple-sub", settings)

    revoke_apple_token("apple-rt-123", settings)
    assert captured[2][0] == "https://appleid.apple.com/auth/revoke"
    assert captured[2][1]["token"] == "apple-rt-123"
    assert captured[2][1]["token_type_hint"] == "refresh_token"

    unlink_kakao_user("12345678", settings)
    assert captured[3][0] == "https://kapi.kakao.com/v1/user/unlink"
    assert captured[3][1] == {"target_id_type": "user_id", "target_id": "12345678"}
    assert captured[3][2] == {"Authorization": "KakaoAK kakao-admin-secret"}


def test_exchange_apple_code_rejects_missing_id_token(monkeypatch):
    settings = _apple_settings()
    monkeypatch.setattr(
        httpx,
        "post",
        lambda url, **kwargs: httpx.Response(
            200,
            json={"access_token": "apple-at", "refresh_token": "apple-rt-only"},
            request=httpx.Request("POST", url),
        ),
    )
    with pytest.raises(OAuthExchangeError):
        exchange_apple_code("apple-auth-code", "apple-sub-123", settings)


def test_revoke_apple_token_raises_provider_revoke_error_on_http_failure(monkeypatch):
    settings = _apple_settings()

    def failing_post(url, **kwargs):
        return httpx.Response(400, json={"error": "invalid_client"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", failing_post)
    with pytest.raises(ProviderRevokeError):
        revoke_apple_token("apple-rt-123", settings)


# ---------------------------------------------------------------------------
# POST /v1/auth/oauth/apple API tests
# ---------------------------------------------------------------------------


def test_apple_oauth_new_user_requires_nickname_before_code_exchange(auth_env, monkeypatch):
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)
    code_exchanged = {"called": False}

    def fail_if_called(*args):
        code_exchanged["called"] = True
        return "should-not-run"

    monkeypatch.setattr("bottleuniverse.auth.router.exchange_apple_code", fail_if_called)

    token = _make_apple_id_token(sub="apple-new-1", raw_nonce="raw-nonce-value-0000000a")
    with TestClient(app) as client:
        res = client.post("/v1/auth/oauth/apple", json={
            "identity_token": token,
            "authorization_code": "code-1",
            "nonce": "raw-nonce-value-0000000a",
            "full_name": "Apple User",
        })
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "nickname_required"
        assert code_exchanged["called"] is False


def test_apple_oauth_signup_login_stores_refresh_token_and_handles_no_email(auth_env, monkeypatch):
    TestingSession, _ = auth_env
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)
    tokens_to_return = iter(["apple-refresh-v1", "apple-refresh-v2", "apple-refresh-no-email"])
    monkeypatch.setattr(
        "bottleuniverse.auth.router.exchange_apple_code",
        lambda code, expected_sub, settings: next(tokens_to_return),
    )

    with TestClient(app) as client:
        id_token_1 = _make_apple_id_token(
            sub="apple-user-1",
            raw_nonce="raw-nonce-value-00000001",
            email="relay@privaterelay.appleid.com",
            email_verified="true",
        )
        signup = client.post("/v1/auth/oauth/apple", json={
            "identity_token": id_token_1,
            "authorization_code": "code-1",
            "nonce": "raw-nonce-value-00000001",
            "full_name": "Kim Bottle",
            "nickname": "AppleTaster",
        })
        assert signup.status_code == 200
        body = signup.json()
        assert body["user"]["email"] == "relay@privaterelay.appleid.com"
        assert body["user"]["display_name"] == "Kim Bottle"
        assert body["user"]["nickname"] == "AppleTaster"
        assert body["user"]["is_email_verified"] is True
        assert "apple-refresh-v1" not in signup.text

        with TestingSession() as db:
            social = db.scalar(select(SocialAccount).where(SocialAccount.provider == "apple",
                                                           SocialAccount.provider_subject == "apple-user-1"))
            assert social is not None
            assert social.provider_refresh_token == "apple-refresh-v1"

        # Existing user login omits nickname and refreshes stored provider_refresh_token
        id_token_2 = _make_apple_id_token(
            sub="apple-user-1",
            raw_nonce="raw-nonce-value-00000002",
            email=None,
            email_verified=None,
        )
        relogin = client.post("/v1/auth/oauth/apple", json={
            "identity_token": id_token_2,
            "authorization_code": "code-2",
            "nonce": "raw-nonce-value-00000002",
        })
        assert relogin.status_code == 200
        assert relogin.json()["user"]["id"] == body["user"]["id"]
        assert relogin.json()["user"]["nickname"] == "AppleTaster"

        with TestingSession() as db:
            social = db.scalar(select(SocialAccount).where(SocialAccount.provider == "apple",
                                                           SocialAccount.provider_subject == "apple-user-1"))
            assert social.provider_refresh_token == "apple-refresh-v2"

        # Apple account without email
        id_token_3 = _make_apple_id_token(
            sub="apple-no-email",
            raw_nonce="raw-nonce-value-00000003",
            email=None,
            email_verified=None,
        )
        no_email = client.post("/v1/auth/oauth/apple", json={
            "identity_token": id_token_3,
            "authorization_code": "code-3",
            "nonce": "raw-nonce-value-00000003",
            "nickname": "NoEmailApple",
        })
        assert no_email.status_code == 200
        assert no_email.json()["user"]["email"] is None
        assert no_email.json()["user"]["is_email_verified"] is False


def test_apple_oauth_errors_do_not_leak_secrets(auth_env, monkeypatch):
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)
    monkeypatch.setattr(
        "bottleuniverse.auth.router.exchange_apple_code",
        lambda code, expected_sub, settings: (_ for _ in ()).throw(OAuthExchangeError("secret-apple-client-secret-leak")),
    )
    id_token = _make_apple_id_token(sub="apple-err-1", raw_nonce="raw-nonce-value-error-01")
    with TestClient(app) as client:
        res = client.post("/v1/auth/oauth/apple", json={
            "identity_token": id_token,
            "authorization_code": "bad-code",
            "nonce": "raw-nonce-value-error-01",
            "nickname": "ErrUser",
        })
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "oauth_exchange_failed"
        assert "secret-apple-client-secret-leak" not in res.text

        short_nonce = client.post("/v1/auth/oauth/apple", json={
            "identity_token": id_token,
            "authorization_code": "bad-code",
            "nonce": "too-short",
            "nickname": "ErrUser",
        })
        assert short_nonce.status_code == 422
        assert short_nonce.json()["error"]["code"] == "validation_error"


# ---------------------------------------------------------------------------
# DELETE /v1/auth/me API tests
# ---------------------------------------------------------------------------


def _seed_user_with_all_owned_data(db, *, nickname: str, email: str, provider: str = "apple",
                                   provider_subject: str = "apple-del-1",
                                   provider_refresh_token: str | None = "apple-rt-del") -> tuple[User, str]:
    from sqlalchemy import text as sa_text
    # Ensure a shared product exists for FK references
    if not db.execute(sa_text("SELECT 1 FROM products WHERE id = 'prod-1'")).first():
        db.execute(sa_text(
            "INSERT INTO products (id, name, brand, category, variety, country, region, description, "
            "attributes, source, search_text, doc_tokens, search_tokens, search_doc, is_active) "
            "VALUES ('prod-1', 'Test Whisky', 'Test', '위스키', '', 'Scotland', '', '', "
            "'{}', 'test', 'test whisky', '[]', '[]', '', 1)"
        ))

    nick_val, nick_key = normalize_nickname(nickname)
    user = User(email=email, nickname=nick_val, nickname_key=nick_key, is_email_verified=True)
    db.add(user)
    db.flush()

    db.add(SocialAccount(
        user_id=user.id,
        provider=provider,
        provider_subject=provider_subject,
        email=email,
        provider_refresh_token=provider_refresh_token,
    ))
    db.add(EmailVerification(
        user_id=user.id,
        token_hash=hashlib.sha256(f"ver-{user.id}".encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    ))
    raw_refresh = f"refresh-{user.id}"
    db.add(RefreshSession(
        user_id=user.id,
        token_hash=hashlib.sha256(raw_refresh.encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    ))
    db.add(UserProduct(
        user_id=user.id,
        product_id="prod-1",
        is_favorite=True,
        tasted_at=datetime.now(timezone.utc),
    ))
    db.add(ScanHistory(
        id=uuid.uuid4(),
        user_id=user.id,
        matched_product_id="prod-1",
        result_status="HIT",
        extraction={"producer": "Test"},
        candidates=[],
    ))
    review_id = uuid.uuid4()
    db.add(ProductReview(
        id=review_id,
        user_id=user.id,
        product_id="prod-1",
        review_type="short",
        body=None,
        content_version=1,
        analysis_status="not_required",
        analysis_attempts=0,
    ))
    db.flush()
    db.add(FlavorObservation(
        id=uuid.uuid4(),
        product_id="prod-1",
        source_type="short_review",
        review_id=review_id,
        sweet=7,
        evidence={},
    ))
    db.commit()
    return user, raw_refresh


def test_delete_me_requires_auth_and_active_user(auth_env):
    TestingSession, settings = auth_env
    with TestClient(app) as client:
        assert client.delete("/v1/auth/me").status_code == 401
        assert client.delete("/v1/auth/me").json()["error"]["code"] == "missing_access_token"
        assert client.delete("/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401

        with TestingSession() as db:
            inactive = User(email="off@example.com", nickname="OffUser", nickname_key="offuser", is_active=False)
            db.add(inactive)
            db.commit()
            token, _ = access_token(inactive.id, settings)

        blocked = client.delete("/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "user_unavailable"


def test_delete_me_revokes_apple_deletes_all_user_data_and_isolates_other_users(auth_env, monkeypatch):
    TestingSession, settings = auth_env
    revoked_tokens: list[str] = []
    monkeypatch.setattr("bottleuniverse.auth.service.revoke_apple_token", lambda rt, s: revoked_tokens.append(rt))

    with TestingSession() as db:
        target, target_refresh = _seed_user_with_all_owned_data(
            db, nickname="TargetUser", email="target@example.com",
            provider="apple", provider_subject="apple-target", provider_refresh_token="apple-rt-target",
        )
        other, other_refresh = _seed_user_with_all_owned_data(
            db, nickname="OtherUser", email="other@example.com",
            provider="google", provider_subject="google-other", provider_refresh_token=None,
        )
        target_id = target.id
        other_id = other.id

    target_access, _ = access_token(target_id, settings)
    other_access, _ = access_token(other_id, settings)

    with TestClient(app) as client:
        res = client.delete("/v1/auth/me", headers={"Authorization": f"Bearer {target_access}"})
        assert res.status_code == 204
        assert res.content == b""
        assert revoked_tokens == ["apple-rt-target"]

        # Old access & refresh tokens are immediately rejected
        assert client.get("/v1/auth/me", headers={"Authorization": f"Bearer {target_access}"}).status_code == 401
        assert client.post("/v1/auth/refresh", json={"refresh_token": target_refresh}).status_code == 401

        # Other user is completely unaffected
        other_me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {other_access}"})
        assert other_me.status_code == 200
        assert other_me.json()["id"] == other_id

    with TestingSession() as db:
        assert db.get(User, target_id) is None
        assert db.scalars(select(SocialAccount).where(SocialAccount.user_id == target_id)).all() == []
        assert db.scalars(select(EmailVerification).where(EmailVerification.user_id == target_id)).all() == []
        assert db.scalars(select(RefreshSession).where(RefreshSession.user_id == target_id)).all() == []
        assert db.scalars(select(UserProduct).where(UserProduct.user_id == target_id)).all() == []
        assert db.scalars(select(ScanHistory).where(ScanHistory.user_id == target_id)).all() == []
        assert db.scalars(select(ProductReview).where(ProductReview.user_id == target_id)).all() == []

        # Other user's rows remain intact
        assert db.get(User, other_id) is not None
        assert len(db.scalars(select(SocialAccount).where(SocialAccount.user_id == other_id)).all()) == 1
        assert len(db.scalars(select(UserProduct).where(UserProduct.user_id == other_id)).all()) == 1
        assert len(db.scalars(select(ScanHistory).where(ScanHistory.user_id == other_id)).all()) == 1
        other_reviews = db.scalars(select(ProductReview).where(ProductReview.user_id == other_id)).all()
        assert len(other_reviews) == 1
        assert len(db.scalars(select(FlavorObservation)).all()) == 1


def test_delete_me_preserves_account_when_apple_revoke_fails(auth_env, monkeypatch):
    TestingSession, settings = auth_env
    monkeypatch.setattr(
        "bottleuniverse.auth.service.revoke_apple_token",
        lambda rt, s: (_ for _ in ()).throw(ProviderRevokeError("apple down")),
    )

    with TestingSession() as db:
        user, _ = _seed_user_with_all_owned_data(
            db, nickname="RetryApple", email="retry@example.com",
            provider="apple", provider_subject="apple-retry", provider_refresh_token="apple-rt-retry",
        )
        user_id = user.id

    tok, _ = access_token(user_id, settings)
    with TestClient(app) as client:
        res = client.delete("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "provider_revoke_failed"
        assert "apple down" not in res.text

        # User still exists and can retry later
        assert client.get("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200

    with TestingSession() as db:
        assert db.get(User, user_id) is not None


def test_delete_me_kakao_unlink_is_best_effort(auth_env, monkeypatch):
    TestingSession, _ = auth_env
    settings_with_kakao = _apple_settings(kakao_admin_key="kakao-admin-key")
    app.dependency_overrides[get_auth_settings] = lambda: settings_with_kakao

    unlink_calls: list[str] = []

    def failing_unlink(subject, settings):
        unlink_calls.append(subject)
        raise ProviderRevokeError("kakao temporary error")

    monkeypatch.setattr("bottleuniverse.auth.service.unlink_kakao_user", failing_unlink)

    with TestingSession() as db:
        user, _ = _seed_user_with_all_owned_data(
            db, nickname="KakaoDel", email="kakao@example.com",
            provider="kakao", provider_subject="99887766", provider_refresh_token=None,
        )
        user_id = user.id

    tok, _ = access_token(user_id, settings_with_kakao)
    with TestClient(app) as client:
        res = client.delete("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
        assert res.status_code == 204
        assert unlink_calls == ["99887766"]

    with TestingSession() as db:
        assert db.get(User, user_id) is None


def test_apple_oauth_rejects_mismatched_code_subject_and_malformed_jwks(auth_env, monkeypatch):
    TestingSession, _ = auth_env
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)
    other_sub_id_token = _make_apple_id_token(sub="apple-attacker-sub", raw_nonce=None)
    monkeypatch.setattr(
        httpx,
        "post",
        lambda url, **kwargs: httpx.Response(
            200,
            json={"access_token": "at", "refresh_token": "attacker-rt", "id_token": other_sub_id_token},
            request=httpx.Request("POST", url),
        ),
    )
    victim_id_token = _make_apple_id_token(sub="apple-victim-sub", raw_nonce="raw-nonce-mismatch-0001")
    with TestClient(app) as client:
        res = client.post("/v1/auth/oauth/apple", json={
            "identity_token": victim_id_token,
            "authorization_code": "attacker-code",
            "nonce": "raw-nonce-mismatch-0001",
            "nickname": "VictimUser",
        })
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "oauth_exchange_failed"

    with TestingSession() as db:
        assert db.scalars(select(User)).all() == []
        assert db.scalars(select(SocialAccount)).all() == []

    # Malformed kid / ValueError during JWKS lookup must map to 401 oauth_exchange_failed (not 500)
    monkeypatch.setattr(
        "bottleuniverse.auth.providers._get_apple_signing_key",
        lambda _tok: (_ for _ in ()).throw(ValueError("malformed kid")),
    )
    with TestClient(app) as client:
        bad_jwks = client.post("/v1/auth/oauth/apple", json={
            "identity_token": victim_id_token,
            "authorization_code": "any-code",
            "nonce": "raw-nonce-mismatch-0001",
            "nickname": "VictimUser",
        })
        assert bad_jwks.status_code == 401
        assert bad_jwks.json()["error"]["code"] == "oauth_exchange_failed"


def test_verified_apple_link_clears_unverified_local_password(auth_env, monkeypatch):
    monkeypatch.setattr("bottleuniverse.auth.router.send_verification_email", lambda *args: None)
    monkeypatch.setattr("bottleuniverse.auth.providers._get_apple_signing_key", lambda _tok: _RSA_PUBLIC)
    monkeypatch.setattr("bottleuniverse.auth.router.exchange_apple_code", lambda code, sub, settings: "apple-rt-link")

    with TestClient(app) as client:
        signup = client.post("/v1/auth/email/signup", json={
            "email": "victim@example.com",
            "password": "attacker-planted-password",
            "nickname": "PreRegistered",
        })
        assert signup.status_code == 202

        id_token = _make_apple_id_token(
            sub="apple-real-owner",
            raw_nonce="raw-nonce-owner-000001",
            email="victim@example.com",
            email_verified="true",
        )
        linked = client.post("/v1/auth/oauth/apple", json={
            "identity_token": id_token,
            "authorization_code": "owner-code",
            "nonce": "raw-nonce-owner-000001",
        })
        assert linked.status_code == 200
        assert linked.json()["user"]["email"] == "victim@example.com"

        # Pre-planted unverified password must NOT work after social verification
        attacker_login = client.post("/v1/auth/email/login", json={
            "email": "victim@example.com",
            "password": "attacker-planted-password",
        })
        assert attacker_login.status_code == 401
        assert attacker_login.json()["error"]["code"] == "invalid_credentials"


def test_delete_me_does_not_unlink_kakao_when_apple_revoke_fails(auth_env, monkeypatch):
    TestingSession, _ = auth_env
    settings_both = _apple_settings(kakao_admin_key="kakao-admin-key")
    app.dependency_overrides[get_auth_settings] = lambda: settings_both

    kakao_unlinked = {"called": False}
    monkeypatch.setattr(
        "bottleuniverse.auth.service.unlink_kakao_user",
        lambda subj, s: kakao_unlinked.__setitem__("called", True),
    )
    monkeypatch.setattr(
        "bottleuniverse.auth.service.revoke_apple_token",
        lambda rt, s: (_ for _ in ()).throw(ProviderRevokeError("apple down")),
    )

    with TestingSession() as db:
        # Insert Kakao row BEFORE Apple row to ensure ordering is explicit, not DB-order dependent
        user, _ = _seed_user_with_all_owned_data(
            db, nickname="DualSocial", email="dual@example.com",
            provider="kakao", provider_subject="11223344", provider_refresh_token=None,
        )
        db.add(SocialAccount(
            user_id=user.id,
            provider="apple",
            provider_subject="apple-dual",
            email="dual@example.com",
            provider_refresh_token="apple-rt-dual",
        ))
        db.commit()
        user_id = user.id

    tok, _ = access_token(user_id, settings_both)
    with TestClient(app) as client:
        res = client.delete("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "provider_revoke_failed"
        assert kakao_unlinked["called"] is False


def test_database_engine_hides_bound_parameters():
    from bottleuniverse.database import engine
    assert engine.hide_parameters is True


def test_openapi_documents_apple_oauth_and_delete_me():
    schema = app.openapi()
    assert "post" in schema["paths"]["/v1/auth/oauth/apple"]
    assert "200" in schema["paths"]["/v1/auth/oauth/apple"]["post"]["responses"]
    assert "delete" in schema["paths"]["/v1/auth/me"]
    assert "204" in schema["paths"]["/v1/auth/me"]["delete"]["responses"]
