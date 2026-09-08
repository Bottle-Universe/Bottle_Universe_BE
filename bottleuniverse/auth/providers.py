from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import httpx

from .config import AuthSettings


@dataclass(frozen=True)
class SocialProfile:
    provider: str
    subject: str
    email: Optional[str]
    email_verified: bool
    display_name: Optional[str]


class OAuthExchangeError(RuntimeError):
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
