from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from pwdlib import PasswordHash

from .config import AuthSettings


password_hash = PasswordHash.recommended()
DUMMY_HASH = password_hash.hash("not-a-real-password")
NICKNAME_PATTERN = re.compile(r"^[A-Za-z0-9_가-힣]{2,20}$")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def normalize_nickname(nickname: str) -> tuple[str, str]:
    value = unicodedata.normalize("NFKC", nickname).strip()
    if not NICKNAME_PATTERN.fullmatch(value):
        raise ValueError("nickname must be 2-20 Korean/English letters, numbers, or underscores")
    return value, value.casefold()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, encoded: Optional[str]) -> bool:
    return password_hash.verify(password, encoded or DUMMY_HASH)


def opaque_token() -> str:
    return secrets.token_urlsafe(48)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def access_token(user_id: str, settings: AuthSettings) -> tuple[str, int]:
    seconds = settings.access_token_minutes * 60
    now = datetime.now(timezone.utc)
    payload = {"sub": user_id, "type": "access", "iat": now, "exp": now + timedelta(seconds=seconds)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256"), seconds


def decode_access_token(token: str, settings: AuthSettings) -> str:
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    if payload.get("type") != "access" or not payload.get("sub"):
        raise jwt.InvalidTokenError("invalid token type")
    return str(payload["sub"])
