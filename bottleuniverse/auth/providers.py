from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx
import jwt

from .config import AuthSettings

APPLE_ISSUER = "https://appleid.apple.com"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_REVOKE_URL = "https://appleid.apple.com/auth/revoke"
KAKAO_UNLINK_URL = "https://kapi.kakao.com/v1/user/unlink"

_apple_jwk_client: Optional[jwt.PyJWKClient] = None


@dataclass(frozen=True)
class SocialProfile:
    provider: str
    subject: str
    email: Optional[str]
    email_verified: bool
    display_name: Optional[str]
    provider_refresh_token: Optional[str] = None


class OAuthExchangeError(RuntimeError):
    pass


class ProviderRevokeError(RuntimeError):
    pass


def _post_form(url: str, data: dict) -> dict:
    try:
        response = httpx.post(url, data=data, timeout=10)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OAuthExchangeError("OAuth token exchange failed") from exc


def exchange_google(code: str, redirect_uri: str, code_verifier: Optional[str], settings: AuthSettings) -> SocialProfile:
    if not settings.google_client_id or not settings.google_client_secret:
        raise OAuthExchangeError("Google OAuth is not configured")
    data = {
        "code": code,
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    if code_verifier:
        data["code_verifier"] = code_verifier
    token = _post_form("https://oauth2.googleapis.com/token", data)
    try:
        response = httpx.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {token['access_token']}"},
            timeout=10,
        )
        response.raise_for_status()
        profile = response.json()
    except (KeyError, httpx.HTTPError, ValueError) as exc:
        raise OAuthExchangeError("Google profile request failed") from exc
    subject = profile.get("sub")
    if not subject:
        raise OAuthExchangeError("Google profile has no subject")
    return SocialProfile(
        provider="google",
        subject=str(subject),
        email=profile.get("email"),
        email_verified=bool(profile.get("email_verified")),
        display_name=profile.get("name"),
    )


def exchange_kakao(code: str, redirect_uri: str, code_verifier: Optional[str], settings: AuthSettings) -> SocialProfile:
    if not settings.kakao_client_id:
        raise OAuthExchangeError("Kakao OAuth is not configured")
    data = {
        "grant_type": "authorization_code",
        "client_id": settings.kakao_client_id,
        "redirect_uri": redirect_uri,
        "code": code,
    }
    if settings.kakao_client_secret:
        data["client_secret"] = settings.kakao_client_secret
    if code_verifier:
        data["code_verifier"] = code_verifier
    token = _post_form("https://kauth.kakao.com/oauth/token", data)
    try:
        response = httpx.get(
            "https://kapi.kakao.com/v2/user/me",
            headers={"Authorization": f"Bearer {token['access_token']}"},
            timeout=10,
        )
        response.raise_for_status()
        profile = response.json()
    except (KeyError, httpx.HTTPError, ValueError) as exc:
        raise OAuthExchangeError("Kakao profile request failed") from exc
    subject = profile.get("id")
    if subject is None:
        raise OAuthExchangeError("Kakao profile has no id")
    account = profile.get("kakao_account") or {}
    email_verified = bool(account.get("is_email_valid") and account.get("is_email_verified"))
    nickname = (account.get("profile") or {}).get("nickname")
    return SocialProfile(
        provider="kakao",
        subject=str(subject),
        email=account.get("email"),
        email_verified=email_verified,
        display_name=nickname,
    )


def _parse_bool_claim(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return False


def _get_apple_signing_key(identity_token: str) -> Any:
    global _apple_jwk_client
    if _apple_jwk_client is None:
        _apple_jwk_client = jwt.PyJWKClient(
            APPLE_JWKS_URL,
            cache_keys=True,
            cache_jwk_set=True,
            lifespan=3600,
            timeout=10,
        )
    return _apple_jwk_client.get_signing_key_from_jwt(identity_token).key


def _decode_apple_jwt(token: str, settings: AuthSettings) -> dict[str, Any]:
    if not settings.apple_client_id:
        raise OAuthExchangeError("Apple OAuth is not configured")
    try:
        signing_key = _get_apple_signing_key(token)
        return jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            audience=settings.apple_client_id,
            issuer=APPLE_ISSUER,
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
    except (jwt.PyJWTError, ValueError, KeyError, OSError) as exc:
        raise OAuthExchangeError("Apple identity token verification failed") from exc


def verify_apple_identity_token(
    identity_token: str,
    nonce: str,
    full_name: Optional[str],
    settings: AuthSettings,
) -> SocialProfile:
    claims = _decode_apple_jwt(identity_token, settings)

    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not token_nonce:
        raise OAuthExchangeError("Apple identity token missing nonce")
    expected_nonce = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(token_nonce.lower(), expected_nonce.lower()):
        raise OAuthExchangeError("Apple identity token nonce mismatch")

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise OAuthExchangeError("Apple identity token missing sub")

    raw_email = claims.get("email")
    email = raw_email.strip() if isinstance(raw_email, str) and raw_email.strip() else None
    email_verified = bool(email) and _parse_bool_claim(claims.get("email_verified"))
    display_name = (full_name or "").strip()[:100] or None

    return SocialProfile(
        provider="apple",
        subject=subject.strip(),
        email=email,
        email_verified=email_verified,
        display_name=display_name,
    )


def apple_client_secret(settings: AuthSettings) -> str:
    private_key = settings.apple_private_key_pem()
    if not (settings.apple_client_id and settings.apple_team_id and settings.apple_key_id and private_key):
        raise OAuthExchangeError("Apple OAuth is not configured")
    now = datetime.now(timezone.utc)
    payload = {
        "iss": settings.apple_team_id,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "aud": APPLE_ISSUER,
        "sub": settings.apple_client_id,
    }
    try:
        return jwt.encode(payload, private_key, algorithm="ES256", headers={"kid": settings.apple_key_id})
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise OAuthExchangeError("Apple client secret generation failed") from exc


def exchange_apple_code(authorization_code: str, expected_subject: str, settings: AuthSettings) -> str:
    client_secret = apple_client_secret(settings)
    token = _post_form(
        APPLE_TOKEN_URL,
        {
            "client_id": settings.apple_client_id,
            "client_secret": client_secret,
            "code": authorization_code,
            "grant_type": "authorization_code",
        },
    )
    exchanged_id_token = token.get("id_token")
    if not isinstance(exchanged_id_token, str) or not exchanged_id_token.strip():
        raise OAuthExchangeError("Apple token response missing id_token")
    exchanged_claims = _decode_apple_jwt(exchanged_id_token.strip(), settings)
    exchanged_sub = exchanged_claims.get("sub")
    if not isinstance(exchanged_sub, str) or not hmac.compare_digest(exchanged_sub.strip(), expected_subject):
        raise OAuthExchangeError("Apple authorization code subject mismatch")

    refresh_token = token.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token.strip():
        raise OAuthExchangeError("Apple token response missing refresh_token")
    return refresh_token.strip()


def revoke_apple_token(refresh_token: str, settings: AuthSettings) -> None:
    try:
        client_secret = apple_client_secret(settings)
    except OAuthExchangeError as exc:
        raise ProviderRevokeError("Apple OAuth is not configured for revocation") from exc
    try:
        response = httpx.post(
            APPLE_REVOKE_URL,
            data={
                "client_id": settings.apple_client_id,
                "client_secret": client_secret,
                "token": refresh_token,
                "token_type_hint": "refresh_token",
            },
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ProviderRevokeError("Apple token revocation failed") from exc


def unlink_kakao_user(provider_subject: str, settings: AuthSettings) -> None:
    if not settings.kakao_admin_key:
        return
    try:
        response = httpx.post(
            KAKAO_UNLINK_URL,
            headers={"Authorization": f"KakaoAK {settings.kakao_admin_key}"},
            data={"target_id_type": "user_id", "target_id": provider_subject},
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ProviderRevokeError("Kakao unlink failed") from exc
