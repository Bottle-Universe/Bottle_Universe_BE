"""Opt-in PostgreSQL integration tests for 0008_apple_auth_delete migration and CASCADE account deletion."""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from bottleuniverse.api import app
from bottleuniverse.auth.config import AuthSettings, get_auth_settings
from bottleuniverse.auth.models import EmailVerification, RefreshSession, SocialAccount, User
from bottleuniverse.auth.security import access_token, normalize_nickname
from bottleuniverse.database import get_db
from bottleuniverse.personal.models import ScanHistory, UserProduct
from bottleuniverse.reviews.models import FlavorObservation, ProductReview

SETTINGS = AuthSettings(
    _env_file=None,
    app_env="development",
    email_backend="console",
    email_verification_url="bottleuniverse://verify",
    google_redirect_uris=None,
    kakao_redirect_uris=None,
    cors_allowed_origins=None,
    apple_client_id="com.bottleuniverse.app",
)


@pytest.fixture(scope="module")
def pg_engine():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL for isolated PostgreSQL integration tests")
    admin = create_engine(url)
    schema = "bu_auth_del_test_" + uuid.uuid4().hex
    with admin.begin() as db:
        db.execute(text("CREATE SCHEMA " + schema))
    engine = create_engine(url, connect_args={"options": "-csearch_path=" + schema})
    config = Config("alembic.ini")
    try:
        with engine.begin() as db:
            config.attributes["connection"] = db
            command.upgrade(config, "head")
        yield engine, config
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text("DROP SCHEMA " + schema + " CASCADE"))
        admin.dispose()


def _seed_full_user(db, *, nickname: str, email: str, provider: str, provider_subject: str,
                    provider_refresh_token: str | None) -> str:
    if not db.execute(text("SELECT 1 FROM products WHERE id = 'pg-prod-1'")).first():
        db.execute(text(
            "INSERT INTO products (id, name, category, country, source, is_active) "
            "VALUES ('pg-prod-1', 'Ardbeg 10', '위스키', 'Scotland', 'test', true)"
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
        token_hash=hashlib.sha256(f"v-{user.id}".encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    ))
    db.add(RefreshSession(
        user_id=user.id,
        token_hash=hashlib.sha256(f"r-{user.id}".encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    ))
    db.add(UserProduct(
        user_id=user.id,
        product_id="pg-prod-1",
        is_favorite=True,
        tasted_at=datetime.now(timezone.utc),
    ))
    db.add(ScanHistory(
        id=uuid.uuid4(),
        user_id=user.id,
        matched_product_id="pg-prod-1",
        result_status="HIT",
        extraction={"producer": "Ardbeg"},
        candidates=[],
    ))
    review_id = uuid.uuid4()
    db.add(ProductReview(
        id=review_id,
        user_id=user.id,
        product_id="pg-prod-1",
        review_type="short",
        body=None,
        content_version=1,
        analysis_status="not_required",
        analysis_attempts=0,
    ))
    db.flush()
    db.add(FlavorObservation(
        id=uuid.uuid4(),
        product_id="pg-prod-1",
        source_type="short_review",
        review_id=review_id,
        peat_smoky=9,
        evidence={},
    ))
    db.commit()
    return user.id


def test_migration_0008_upgrade_downgrade_roundtrip(pg_engine):
    engine, config = pg_engine

    cols = {c["name"] for c in inspect(engine).get_columns("social_accounts")}
    assert "provider_refresh_token" in cols

    with engine.begin() as db:
        config.attributes["connection"] = db
        command.downgrade(config, "0007_products_country_name")
    cols_after_down = {c["name"] for c in inspect(engine).get_columns("social_accounts")}
    assert "provider_refresh_token" not in cols_after_down

    with engine.begin() as db:
        config.attributes["connection"] = db
        command.upgrade(config, "head")
    cols_after_up = {c["name"] for c in inspect(engine).get_columns("social_accounts")}
    assert "provider_refresh_token" in cols_after_up


def test_postgres_delete_me_and_native_cascade(pg_engine, monkeypatch):
    engine, _ = pg_engine
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    revoked: list[str] = []
    monkeypatch.setattr("bottleuniverse.auth.service.revoke_apple_token", lambda rt, s: revoked.append(rt))

    with SessionLocal() as db:
        api_user_id = _seed_full_user(
            db, nickname="PgApiUser", email="pg-api@example.com",
            provider="apple", provider_subject="pg-apple-1", provider_refresh_token="pg-apple-rt",
        )
        cascade_user_id = _seed_full_user(
            db, nickname="PgCascadeUser", email="pg-cascade@example.com",
            provider="google", provider_subject="pg-google-1", provider_refresh_token=None,
        )

    def override_db():
        with SessionLocal() as session:
            yield session

    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_auth_settings] = lambda: SETTINGS
    try:
        tok, _ = access_token(api_user_id, SETTINGS)
        with TestClient(app) as client:
            res = client.delete("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
            assert res.status_code == 204
            assert revoked == ["pg-apple-rt"]
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)

    # Now verify native PostgreSQL ON DELETE CASCADE directly on users table for cascade_user_id
    with SessionLocal() as db:
        db.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": cascade_user_id})
        db.commit()

        for table in (
            "users",
            "social_accounts",
            "email_verifications",
            "refresh_sessions",
            "user_products",
            "scan_histories",
            "product_reviews",
            "flavor_observations",
        ):
            count = db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            assert count == 0, f"Expected {table} to be empty after account deletion, got {count}"

        # Shared product row must remain intact
        assert db.execute(text("SELECT count(*) FROM products WHERE id = 'pg-prod-1'")).scalar_one() == 1
