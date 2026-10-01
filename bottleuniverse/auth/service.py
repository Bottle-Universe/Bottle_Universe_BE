from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import AuthSettings
from .models import EmailVerification, RefreshSession, SocialAccount, User
from .providers import SocialProfile
from .security import (
    access_token,
    hash_password,
    normalize_email,
    normalize_nickname,
    opaque_token,
    token_digest,
    verify_password,
)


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


def authenticate_social(db: Session, profile: SocialProfile, nickname: Optional[str] = None) -> User:
    social = db.scalar(select(SocialAccount).where(
        SocialAccount.provider == profile.provider,
        SocialAccount.provider_subject == profile.subject,
    ))
    if social:
        user = db.get(User, social.user_id)
        if not user or not user.is_active:
            raise AuthError("user_unavailable", 403)
        return user

    provider_email = normalize_email(profile.email) if profile.email else None
    trusted_email = provider_email if profile.email_verified else None
    user = db.scalar(select(User).where(User.email == trusted_email)) if trusted_email else None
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
