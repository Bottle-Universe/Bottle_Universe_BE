from pydantic import BaseModel, ConfigDict, EmailStr, Field
from typing import Optional


class EmailSignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    nickname: str = Field(min_length=2, max_length=20)
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=100)


class EmailLoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ResendVerificationIn(BaseModel):
    email: EmailStr


class VerifyEmailIn(BaseModel):
    token: str = Field(min_length=20, max_length=256)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=256)


class OAuthCodeIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "code": "authorization-code-from-provider",
                "redirect_uri": "http://localhost:8000/docs",
                "nickname": "BottleFriend",
            }
        }
    )

    code: str = Field(min_length=2, max_length=4096)
    redirect_uri: str = Field(min_length=3, max_length=2048)
    code_verifier: Optional[str] = Field(default=None, max_length=256)
    nickname: Optional[str] = Field(default=None, min_length=2, max_length=20)


class AppleOAuthIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "identity_token": "eyJhbGciOiJSUzI1NiIsImtpZCI6Ii4uLiJ9...",
                "authorization_code": "c1234567890abcdef",
                "nonce": "raw-unhashed-nonce-string",
                "full_name": "Bottle Explorer",
                "nickname": "BottleFriend",
            }
        }
    )

    identity_token: str = Field(min_length=20, max_length=8192)
    authorization_code: str = Field(min_length=2, max_length=4096)
    nonce: str = Field(min_length=16, max_length=512)
    full_name: Optional[str] = Field(default=None, max_length=100)
    nickname: Optional[str] = Field(default=None, min_length=2, max_length=20)


class UserOut(BaseModel):
    id: str
    email: Optional[str]
    display_name: Optional[str]
    nickname: str
    is_email_verified: bool


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class MessageOut(BaseModel):
    message: str
