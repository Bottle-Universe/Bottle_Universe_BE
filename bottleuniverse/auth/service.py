from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import AuthSettings
from .models import EmailVerification, RefreshSession, SocialAccount, User
from .providers import ProviderRevokeError, SocialProfile, revoke_apple_token, unlink_kakao_user
from .security import (
    access_token,
    hash_password,
    normalize_email,
    normalize_nickname,
    opaque_token,
    token_digest,
    verify_password,
)

logger = logging.getLogger(__name__)


class AuthError(RuntimeError):
    def __init__(self, code: str, status_code: int = 400):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _nickname_parts(nickname: str) -> tuple[str, str]:
    try:
        return normalize_nickname(nickname)
    except ValueError as exc:
        raise AuthError("invalid_nickname", 422) from exc


def register_email(
    db: Session,
    email: str,
    password: str,
    nickname: str,
    display_name: Optional[str],
) -> tuple[User, str]:
    normalized = normalize_email(email)
    nickname_value, nickname_key = _nickname_parts(nickname)
    existing = db.scalar(select(User).where(User.email == normalized))
    if existing:
        raise AuthError("email_already_registered", 409)
    if db.scalar(select(User.id).where(User.nickname_key == nickname_key)):
        raise AuthError("nickname_already_taken", 409)
    user = User(
        email=normalized,
        password_hash=hash_password(password),
        display_name=display_name,
        nickname=nickname_value,
        nickname_key=nickname_key,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if db.scalar(select(User.id).where(User.nickname_key == nickname_key)):
            raise AuthError("nickname_already_taken", 409) from exc
        raise AuthError("email_already_registered", 409) from exc
    raw_token = opaque_token()
    db.add(EmailVerification(
        user_id=user.id,
        token_hash=token_digest(raw_token),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    ))
    db.commit()
    return user, raw_token


def verify_email(db: Session, raw_token: str) -> User:
    record = db.scalar(select(EmailVerification).where(EmailVerification.token_hash == token_digest(raw_token)))
    now = datetime.now(timezone.utc)
    if not record or record.used_at or _aware(record.expires_at) <= now:
        raise AuthError("invalid_or_expired_verification_token")
    user = db.get(User, record.user_id)
    if not user or not user.is_active:
        raise AuthError("user_unavailable", 403)
    record.used_at = now
    user.is_email_verified = True
    db.commit()
    return user


def renew_email_verification(db: Session, email: str) -> Optional[str]:
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    if not user or not user.is_active or user.is_email_verified or not user.password_hash:
        return None
    now = datetime.now(timezone.utc)
    db.execute(update(EmailVerification).where(
        EmailVerification.user_id == user.id,
        EmailVerification.used_at.is_(None),
    ).values(used_at=now))
    raw_token = opaque_token()
    db.add(EmailVerification(
        user_id=user.id,
        token_hash=token_digest(raw_token),
        expires_at=now + timedelta(hours=24),
    ))
    db.commit()
    return raw_token


def authenticate_email(db: Session, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    if not user or not verify_password(password, user.password_hash):
        raise AuthError("invalid_credentials", 401)
    if not user.is_active:
        raise AuthError("user_unavailable", 403)
    if not user.is_email_verified:
        raise AuthError("email_not_verified", 403)
    return user


def preflight_social_login(db: Session, profile: SocialProfile, nickname: Optional[str] = None) -> None:
    """Validate user availability and nickname before consuming an external code (e.g. Apple)."""
    social = db.scalar(select(SocialAccount).where(
        SocialAccount.provider == profile.provider,
        SocialAccount.provider_subject == profile.subject,
    ))
    if social:
        user = db.get(User, social.user_id)
        if not user or not user.is_active:
            raise AuthError("user_unavailable", 403)
        return

    provider_email = normalize_email(profile.email) if profile.email else None
    trusted_email = provider_email if profile.email_verified else None
    user = db.scalar(select(User).where(User.email == trusted_email)) if trusted_email else None
    if user:
        if not user.is_active:
            raise AuthError("user_unavailable", 403)
        return

    if not nickname:
        raise AuthError("nickname_required", 422)
    _, nickname_key = _nickname_parts(nickname)
    if db.scalar(select(User.id).where(User.nickname_key == nickname_key)):
        raise AuthError("nickname_already_taken", 409)


def authenticate_social(db: Session, profile: SocialProfile, nickname: Optional[str] = None) -> User:
    social = db.scalar(select(SocialAccount).where(
        SocialAccount.provider == profile.provider,
        SocialAccount.provider_subject == profile.subject,
    ))
    if social:
        user = db.scalar(select(User).where(User.id == social.user_id).with_for_update())
        if not user or not user.is_active:
            raise AuthError("user_unavailable", 403)
        dirty = False
        if profile.provider_refresh_token and social.provider_refresh_token != profile.provider_refresh_token:
            social.provider_refresh_token = profile.provider_refresh_token
            dirty = True
        if not user.display_name and profile.display_name:
            user.display_name = profile.display_name
            dirty = True
        if dirty:
            db.commit()
        return user

    provider_email = normalize_email(profile.email) if profile.email else None
    trusted_email = provider_email if profile.email_verified else None
    user = db.scalar(select(User).where(User.email == trusted_email).with_for_update()) if trusted_email else None
    nickname_key = None
    if not user:
        if not nickname:
            raise AuthError("nickname_required", 422)
        nickname_value, nickname_key = _nickname_parts(nickname)
        if db.scalar(select(User.id).where(User.nickname_key == nickname_key)):
            raise AuthError("nickname_already_taken", 409)
        user = User(
            email=trusted_email,
            display_name=profile.display_name,
            nickname=nickname_value,
            nickname_key=nickname_key,
            is_email_verified=bool(trusted_email),
        )
        db.add(user)
    else:
        if not user.is_active:
            raise AuthError("user_unavailable", 403)
        if not user.is_email_verified:
            # Clear any unverified local password so a pre-planted password cannot take over the account.
            user.password_hash = None
            db.execute(delete(EmailVerification).where(EmailVerification.user_id == user.id))
            user.is_email_verified = True
        if not user.display_name and profile.display_name:
            user.display_name = profile.display_name
    try:
        db.flush()
        db.add(SocialAccount(
            user_id=user.id,
            provider=profile.provider,
            provider_subject=profile.subject,
            email=provider_email,
            provider_refresh_token=profile.provider_refresh_token,
        ))
        db.commit()
        return user
    except IntegrityError as exc:
        db.rollback()
        if nickname_key and db.scalar(select(User.id).where(User.nickname_key == nickname_key)):
            raise AuthError("nickname_already_taken", 409) from exc
        social = db.scalar(select(SocialAccount).where(
            SocialAccount.provider == profile.provider,
            SocialAccount.provider_subject == profile.subject,
        ))
        if not social:
            raise AuthError("social_account_conflict", 409) from exc
        existing = db.get(User, social.user_id)
        if not existing or not existing.is_active:
            raise AuthError("user_unavailable", 403)
        if profile.provider_refresh_token and social.provider_refresh_token != profile.provider_refresh_token:
            social.provider_refresh_token = profile.provider_refresh_token
            db.commit()
        return existing


def issue_tokens(db: Session, user: User, settings: AuthSettings) -> dict:
    if not user.is_active:
        raise AuthError("user_unavailable", 403)
    access, expires_in = access_token(user.id, settings)
    raw_refresh = opaque_token()
    db.add(RefreshSession(
        user_id=user.id,
        token_hash=token_digest(raw_refresh),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days),
    ))
    db.commit()
    return {"access_token": access, "refresh_token": raw_refresh, "expires_in": expires_in, "user": user}


def rotate_refresh_token(db: Session, raw_token: str, settings: AuthSettings) -> dict:
    session = db.scalar(select(RefreshSession).where(RefreshSession.token_hash == token_digest(raw_token)))
    now = datetime.now(timezone.utc)
    if not session or session.revoked_at or _aware(session.expires_at) <= now:
        raise AuthError("invalid_refresh_token", 401)
    user = db.get(User, session.user_id)
    if not user or not user.is_active:
        raise AuthError("user_unavailable", 403)
    session.revoked_at = now
    access, expires_in = access_token(user.id, settings)
    new_raw = opaque_token()
    replacement = RefreshSession(
        user_id=user.id,
        token_hash=token_digest(new_raw),
        expires_at=now + timedelta(days=settings.refresh_token_days),
    )
    db.add(replacement)
    db.flush()
    session.replaced_by_id = replacement.id
    db.commit()
    return {"access_token": access, "refresh_token": new_raw, "expires_in": expires_in, "user": user}


def revoke_refresh_token(db: Session, raw_token: str) -> None:
    session = db.scalar(select(RefreshSession).where(RefreshSession.token_hash == token_digest(raw_token)))
    if session and not session.revoked_at:
        session.revoked_at = datetime.now(timezone.utc)
        db.commit()


def delete_account(db: Session, user: User, settings: AuthSettings) -> None:
    """Revoke external sign-in tokens and permanently delete the user and all owned data."""
    from ..personal.models import ScanHistory, UserProduct
    from ..reviews.models import FlavorObservation, ProductReview

    def _revoke_apple(tokens: set[str], already_revoked: set[str]) -> None:
        for rt in tokens:
            if rt in already_revoked:
                continue
            try:
                revoke_apple_token(rt, settings)
            except ProviderRevokeError as exc:
                logger.warning("Apple token revocation failed during account deletion")
                raise AuthError("provider_revoke_failed", 503) from exc
            already_revoked.add(rt)

    # 1. Revoke known Apple refresh tokens before acquiring the row lock (avoids holding locks during HTTP I/O).
    initial_socials = list(db.scalars(select(SocialAccount).where(SocialAccount.user_id == user.id)))
    revoked_apple_tokens: set[str] = set()
    _revoke_apple(
        {s.provider_refresh_token for s in initial_socials if s.provider == "apple" and s.provider_refresh_token},
        revoked_apple_tokens,
    )

    # 2. Lock the user row to serialize against concurrent logins, and revoke any newly stored Apple token.
    locked_user = db.scalar(select(User).where(User.id == user.id).with_for_update())
    if not locked_user:
        return
    socials = list(db.scalars(select(SocialAccount).where(SocialAccount.user_id == user.id)))
    _revoke_apple(
        {s.provider_refresh_token for s in socials if s.provider == "apple" and s.provider_refresh_token},
        revoked_apple_tokens,
    )

    # 3. Best-effort Kakao unlink only after required Apple revocations succeed.
    for social in socials:
        if social.provider == "kakao" and settings.kakao_admin_key:
            try:
                unlink_kakao_user(social.provider_subject, settings)
            except ProviderRevokeError:
                logger.warning("Best-effort Kakao unlink failed during account deletion; proceeding")

    # 4. Delete all user-owned rows explicitly (works identically on SQLite tests and PostgreSQL CASCADE).
    review_ids = select(ProductReview.id).where(ProductReview.user_id == user.id)
    db.execute(delete(FlavorObservation).where(FlavorObservation.review_id.in_(review_ids)))
    db.execute(delete(ProductReview).where(ProductReview.user_id == user.id))
    db.execute(delete(UserProduct).where(UserProduct.user_id == user.id))
    db.execute(delete(ScanHistory).where(ScanHistory.user_id == user.id))
    db.execute(delete(EmailVerification).where(EmailVerification.user_id == user.id))
    db.execute(delete(RefreshSession).where(RefreshSession.user_id == user.id))
    db.execute(delete(SocialAccount).where(SocialAccount.user_id == user.id))
    db.execute(delete(User).where(User.id == user.id))
    db.commit()
