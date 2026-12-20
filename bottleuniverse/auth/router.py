from __future__ import annotations

from dataclasses import replace
import jwt
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..database import get_db
from .config import AuthSettings, get_auth_settings
from .mailer import EmailDeliveryError, send_verification_email
from .models import User
from .providers import (
    OAuthExchangeError,
    exchange_apple_code,
    exchange_google,
    exchange_kakao,
    verify_apple_identity_token,
)
from .schemas import (
    AppleOAuthIn,
    EmailLoginIn,
    EmailSignupIn,
    MessageOut,
    OAuthCodeIn,
    RefreshIn,
    ResendVerificationIn,
    TokenOut,
    UserOut,
    VerifyEmailIn,
)
from .security import decode_access_token
from .service import (
    AuthError,
    authenticate_email,
    authenticate_social,
    delete_account,
    issue_tokens,
    preflight_social_login,
    register_email,
    renew_email_verification,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_email,
)


router = APIRouter(prefix="/v1/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)


def _raise_auth(exc: AuthError) -> None:
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})


def _tokens(payload: dict) -> TokenOut:
    user = payload.pop("user")
    return TokenOut(**payload, user=UserOut.model_validate(user, from_attributes=True))


def current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
    db: Session = Depends(get_db),
    settings: AuthSettings = Depends(get_auth_settings),
) -> User:
    if not credentials:
        raise HTTPException(status_code=401, detail={"code": "missing_access_token"})
    try:
        user_id = decode_access_token(credentials.credentials, settings)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail={"code": "invalid_access_token"})
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=401, detail={"code": "invalid_access_token"})
    if not user.is_active:
        raise HTTPException(status_code=403, detail={"code": "user_unavailable"})
    return user


@router.post("/email/signup", response_model=MessageOut, status_code=202)
def email_signup(body: EmailSignupIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    try:
        _, token = register_email(db, str(body.email), body.password, body.nickname, body.display_name)
        send_verification_email(str(body.email), token, settings)
    except AuthError as exc:
        _raise_auth(exc)
    except EmailDeliveryError:
        raise HTTPException(status_code=503, detail={"code": "email_delivery_failed"})
    return MessageOut(message="verification_email_sent")


@router.post("/email/resend", response_model=MessageOut, status_code=202)
def resend_verification(body: ResendVerificationIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    token = renew_email_verification(db, str(body.email))
    if token:
        try:
            send_verification_email(str(body.email), token, settings)
        except EmailDeliveryError:
            raise HTTPException(status_code=503, detail={"code": "email_delivery_failed"})
    return MessageOut(message="verification_email_sent_if_eligible")


@router.post("/email/verify", response_model=TokenOut)
def email_verify(body: VerifyEmailIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    try:
        return _tokens(issue_tokens(db, verify_email(db, body.token), settings))
    except AuthError as exc:
        _raise_auth(exc)


@router.post("/email/login", response_model=TokenOut)
def email_login(body: EmailLoginIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    try:
        return _tokens(issue_tokens(db, authenticate_email(db, str(body.email), body.password), settings))
    except AuthError as exc:
        _raise_auth(exc)


def _social(provider: str, body: OAuthCodeIn, db: Session, settings: AuthSettings) -> TokenOut:
    if body.redirect_uri not in settings.redirect_uris_for(provider):
        raise HTTPException(status_code=400, detail={"code": "invalid_redirect_uri"})
    try:
        profile = (exchange_google if provider == "google" else exchange_kakao)(
            body.code, body.redirect_uri, body.code_verifier, settings
        )
        return _tokens(issue_tokens(db, authenticate_social(db, profile, body.nickname), settings))
    except OAuthExchangeError:
        raise HTTPException(status_code=401, detail={"code": "oauth_exchange_failed"})
    except AuthError as exc:
        _raise_auth(exc)


@router.post("/oauth/google", response_model=TokenOut)
def google_login(body: OAuthCodeIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    return _social("google", body, db, settings)


@router.post("/oauth/kakao", response_model=TokenOut)
def kakao_login(body: OAuthCodeIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    return _social("kakao", body, db, settings)


@router.post("/oauth/apple", response_model=TokenOut)
def apple_login(body: AppleOAuthIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    try:
        profile = verify_apple_identity_token(body.identity_token, body.nonce, body.full_name, settings)
        preflight_social_login(db, profile, body.nickname)
        refresh_token = exchange_apple_code(body.authorization_code, profile.subject, settings)
        profile_with_token = replace(profile, provider_refresh_token=refresh_token)
        return _tokens(issue_tokens(db, authenticate_social(db, profile_with_token, body.nickname), settings))
    except OAuthExchangeError:
        raise HTTPException(status_code=401, detail={"code": "oauth_exchange_failed"})
    except AuthError as exc:
        _raise_auth(exc)


@router.post("/refresh", response_model=TokenOut)
def refresh(body: RefreshIn, db: Session = Depends(get_db), settings: AuthSettings = Depends(get_auth_settings)):
    try:
        return _tokens(rotate_refresh_token(db, body.refresh_token, settings))
    except AuthError as exc:
        _raise_auth(exc)


@router.post("/logout", response_model=MessageOut)
def logout(body: RefreshIn, db: Session = Depends(get_db)):
    revoke_refresh_token(db, body.refresh_token)
    return MessageOut(message="logged_out")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return UserOut.model_validate(user, from_attributes=True)


@router.delete("/me", status_code=204)
def delete_me(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: AuthSettings = Depends(get_auth_settings),
):
    try:
        delete_account(db, user, settings)
    except AuthError as exc:
        _raise_auth(exc)
    return Response(status_code=204)
