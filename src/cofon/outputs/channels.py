"""SMS (seven.io) und E-Mail (SMTP mit TLS). Ohne Zugangsdaten wird nichts gesendet."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import smtplib
import ssl
import time
from email.message import EmailMessage
from typing import Protocol

import httpx

from cofon import secrets

log = logging.getLogger("cofon.outputs")


class SendError(Exception):
    pass


class Sms(Protocol):
    async def send(self, to: str, text: str) -> None: ...


class Mail(Protocol):
    async def send(self, to: str, subject: str, text: str) -> None: ...


class SevenSms:
    URL = "https://gateway.seven.io/api/sms"

    def __init__(self, api_key: str, sender: str, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=4)
        self.api_key = api_key
        self.sender = sender[:11]

    async def send(self, to: str, text: str) -> None:
        try:
            response = await self.client.post(
                self.URL,
                headers={"X-Api-Key": self.api_key, "Accept": "application/json"},
                data={"to": to, "text": text[:1500], "from": self.sender},
            )
            response.raise_for_status()
            code = str(response.json().get("success"))
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise SendError(type(exc).__name__) from exc
        if code != "100":
            raise SendError(f"seven_{code}")


class SmtpMail:
    def __init__(self, host: str, port: int, user: str, password: str, sender: str):
        self.host, self.port, self.user, self.password = host, port, user, password
        self.sender = sender

    def _send(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        if self.port == 465:
            with smtplib.SMTP_SSL(self.host, self.port, context=context, timeout=6) as smtp:
                smtp.login(self.user, self.password)
                smtp.send_message(message)
            return
        with smtplib.SMTP(self.host, self.port, timeout=6) as smtp:
            smtp.starttls(context=context)  # ohne TLS wird nicht gesendet
            smtp.login(self.user, self.password)
            smtp.send_message(message)

    async def send(self, to: str, subject: str, text: str) -> None:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self.sender, to, subject
        message.set_content(text)
        try:
            await asyncio.to_thread(self._send, message)
        except (OSError, smtplib.SMTPException) as exc:
            raise SendError(type(exc).__name__) from exc


class WebhookSender:
    """Signierte Meldung an ein System des Kunden. Nur https, keine Weiterleitungen."""

    def __init__(self, secret_for, client: httpx.AsyncClient | None = None, now=time.time):
        self.secret_for = secret_for  # tenant_id -> Geheimnis
        self.client = client or httpx.AsyncClient(timeout=5, follow_redirects=False)
        self.now = now

    async def send(self, url: str, tenant_id: str, body: str) -> None:
        secret = self.secret_for(tenant_id)
        if not url.startswith("https://") or not secret:
            raise SendError("webhook_config")
        stamp = str(int(self.now()))
        signature = hmac.new(secret.encode(), f"{stamp}.{body}".encode(), hashlib.sha256)
        try:
            response = await self.client.post(
                url,
                content=body.encode(),
                headers={
                    "Content-Type": "application/json",
                    "CoFon-Timestamp": stamp,
                    "CoFon-Signature": f"v1={signature.hexdigest()}",
                },
            )
        except httpx.HTTPError as exc:
            raise SendError(type(exc).__name__) from exc
        if not 200 <= response.status_code < 300:
            raise SendError(f"http_{response.status_code}")


def sms_from_env() -> Sms | None:
    key = secrets.optional("COFON_SMS_API_KEY")
    if not key:
        log.warning("channel_not_configured", extra={"channel": "sms"})
        return None
    return SevenSms(key, secrets.optional("COFON_SMS_SENDER") or "CoFon")


def mail_from_env() -> Mail | None:
    host = secrets.optional("COFON_SMTP_HOST")
    if not host:
        log.warning("channel_not_configured", extra={"channel": "email"})
        return None
    return SmtpMail(
        host,
        int(secrets.optional("COFON_SMTP_PORT") or 587),
        secrets.required("COFON_SMTP_USER"),
        secrets.required("COFON_SMTP_PASSWORD"),
        secrets.required("COFON_MAIL_FROM"),
    )
