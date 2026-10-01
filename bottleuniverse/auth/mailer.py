from __future__ import annotations

import smtplib
from email.message import EmailMessage
from urllib.parse import urlencode

from .config import AuthSettings


class EmailDeliveryError(RuntimeError):
    pass


def send_verification_email(email: str, token: str, settings: AuthSettings) -> None:
    url = f"{settings.email_verification_url}?{urlencode({'token': token})}"
    if settings.email_backend == "console":
        print(f"[email-verification] to={email} url={url}")
        return
    if settings.email_backend != "smtp" or not settings.smtp_host:
        raise EmailDeliveryError("Email delivery is not configured")
    message = EmailMessage()
    message["Subject"] = "Bottle Universe 이메일 인증"
    message["From"] = settings.email_from
    message["To"] = email
    message.set_content(f"다음 링크에서 이메일을 인증해 주세요.\n\n{url}\n")
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password or "")
            smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailDeliveryError("Email delivery failed") from exc
