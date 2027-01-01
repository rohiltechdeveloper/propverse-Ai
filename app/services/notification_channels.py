"""Real External Notification Channel Providers (SMTP Email, Twilio SMS, WhatsApp).

In-app notifications (`NOTIFICATION_PROVIDER=in_app`) continue to run via `notification_service.py`
without external dependencies. When external channels (`email`, `sms`, `whatsapp`) are requested
and configured via `.env`, this module dispatches real outbound messages safely and fails closed
whenever provider credentials are missing.
"""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage
import logging
import smtplib
from typing import Any, Callable, Optional

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Property, User
from app.owner_manager_models import BrokerFollowupTask, PropertyViewing
from app.services.broker_events import sanitize_broker_error_message
from app.services.calendar_service import build_viewing_ics_invite

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChannelDeliveryResult:
    delivered: bool
    provider: str
    channel: str
    configured: bool = True
    external_message_id: Optional[str] = None
    error: Optional[str] = None


def is_email_configured() -> bool:
    return bool((settings.SMTP_HOST or "").strip() and (settings.SMTP_FROM_EMAIL or settings.SMTP_USERNAME or "").strip())


def is_sms_configured() -> bool:
    return bool(
        (settings.TWILIO_ACCOUNT_SID or "").strip()
        and (settings.TWILIO_AUTH_TOKEN or "").strip()
        and (settings.TWILIO_FROM_PHONE or "").strip()
    )


def is_whatsapp_configured() -> bool:
    cloud_ok = bool(
        (settings.WHATSAPP_CLOUD_ACCESS_TOKEN or "").strip()
        and (settings.WHATSAPP_CLOUD_PHONE_NUMBER_ID or "").strip()
    )
    twilio_wa_ok = bool(
        (settings.TWILIO_ACCOUNT_SID or "").strip()
        and (settings.TWILIO_AUTH_TOKEN or "").strip()
        and (settings.TWILIO_WHATSAPP_FROM or "").strip()
    )
    return cloud_ok or twilio_wa_ok


def is_channel_configured(channel: str) -> bool:
    clean = (channel or "").strip().lower()
    if clean == "in_app":
        return True
    if clean == "email":
        return is_email_configured()
    if clean == "sms":
        return is_sms_configured()
    if clean == "whatsapp":
        return is_whatsapp_configured()
    return False


class SmtpEmailChannelProvider:
    """Delivers real outbound emails (with optional `.ics` calendar invites) over SMTP."""

    provider_name = "smtp"

    def __init__(self, *, smtp_factory: Optional[Callable[..., Any]] = None) -> None:
        self._smtp_factory = smtp_factory

    def send(
        self,
        *,
        to_email: str,
        subject: str,
        body: str,
        ics_content: Optional[str] = None,
    ) -> ChannelDeliveryResult:
        host = (settings.SMTP_HOST or "").strip()
        from_addr = (settings.SMTP_FROM_EMAIL or settings.SMTP_USERNAME or "").strip()
        if not host or not from_addr:
            return ChannelDeliveryResult(
                delivered=False,
                provider=self.provider_name,
                channel="email",
                configured=False,
                error="SMTP email provider credentials are not configured.",
            )
        if not to_email or "@" not in to_email:
            return ChannelDeliveryResult(
                delivered=False,
                provider=self.provider_name,
                channel="email",
                configured=True,
                error="Recipient email address is missing or invalid.",
            )

        msg = EmailMessage()
        msg["From"] = from_addr
        msg["To"] = to_email.strip()
        msg["Subject"] = subject.strip()[:200] or "Propverse Notification"
        msg.set_content(body.strip())

        if ics_content:
            msg.add_attachment(
                ics_content.encode("utf-8"),
                maintype="text",
                subtype="calendar",
                filename="viewing_invite.ics",
            )

        try:
            port = int(settings.SMTP_PORT or 587)
            if self._smtp_factory is not None:
                client = self._smtp_factory(host, port, timeout=15)
            elif settings.SMTP_USE_SSL:
                client = smtplib.SMTP_SSL(host, port, timeout=15)
            else:
                client = smtplib.SMTP(host, port, timeout=15)

            with client as server:
                if settings.SMTP_USE_TLS and not settings.SMTP_USE_SSL and hasattr(server, "starttls"):
                    server.starttls()
                user = (settings.SMTP_USERNAME or "").strip()
                pwd = (settings.SMTP_PASSWORD or "").strip()
                if user and pwd:
                    server.login(user, pwd)
                server.send_message(msg)

            return ChannelDeliveryResult(
                delivered=True,
                provider=self.provider_name,
                channel="email",
                configured=True,
                external_message_id=str(msg.get("Message-ID") or "smtp-sent"),
            )
        except Exception as exc:
            return ChannelDeliveryResult(
                delivered=False,
                provider=self.provider_name,
                channel="email",
                configured=True,
                error=sanitize_broker_error_message(f"SMTP delivery failed: {type(exc).__name__}"),
            )


class TwilioSmsChannelProvider:
    """Delivers real outbound SMS messages via Twilio REST API."""

    provider_name = "twilio_sms"

    def __init__(self, *, transport: Optional[httpx.BaseTransport] = None) -> None:
        self._transport = transport

    def send(self, *, to_phone: str, body: str) -> ChannelDeliveryResult:
        sid = (settings.TWILIO_ACCOUNT_SID or "").strip()
        token = (settings.TWILIO_AUTH_TOKEN or "").strip()
        from_phone = (settings.TWILIO_FROM_PHONE or "").strip()
        if not sid or not token or not from_phone:
            return ChannelDeliveryResult(
                delivered=False,
                provider=self.provider_name,
                channel="sms",
                configured=False,
                error="Twilio SMS credentials are not configured.",
            )
        clean_to = (to_phone or "").strip()
        if not clean_to:
            return ChannelDeliveryResult(
                delivered=False,
                provider=self.provider_name,
                channel="sms",
                configured=True,
                error="Recipient phone number is missing.",
            )

        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        try:
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                resp = client.post(
                    url,
                    auth=(sid, token),
                    data={"From": from_phone, "To": clean_to, "Body": body.strip()[:1600]},
                )
            if resp.status_code >= 400:
                return ChannelDeliveryResult(
                    delivered=False,
                    provider=self.provider_name,
                    channel="sms",
                    configured=True,
                    error=f"Twilio SMS returned HTTP {resp.status_code}.",
                )
            data = resp.json() if resp.content else {}
            return ChannelDeliveryResult(
                delivered=True,
                provider=self.provider_name,
                channel="sms",
                configured=True,
                external_message_id=str(data.get("sid") or "twilio-sms-sent"),
            )
        except Exception as exc:
            return ChannelDeliveryResult(
                delivered=False,
                provider=self.provider_name,
                channel="sms",
                configured=True,
                error=sanitize_broker_error_message(f"Twilio SMS error: {type(exc).__name__}"),
            )


class WhatsAppChannelProvider:
    """Delivers real WhatsApp messages via Meta Cloud API or Twilio WhatsApp."""

    def __init__(self, *, transport: Optional[httpx.BaseTransport] = None) -> None:
        self._transport = transport

    def send(self, *, to_phone: str, body: str) -> ChannelDeliveryResult:
        cloud_token = (settings.WHATSAPP_CLOUD_ACCESS_TOKEN or "").strip()
        cloud_phone_id = (settings.WHATSAPP_CLOUD_PHONE_NUMBER_ID or "").strip()
        clean_to = (to_phone or "").strip()

        if cloud_token and cloud_phone_id:
            if not clean_to:
                return ChannelDeliveryResult(
                    delivered=False,
                    provider="whatsapp_cloud",
                    channel="whatsapp",
                    configured=True,
                    error="Recipient phone number is missing.",
                )
            url = f"https://graph.facebook.com/v20.0/{cloud_phone_id}/messages"
            try:
                with httpx.Client(timeout=15.0, transport=self._transport) as client:
                    resp = client.post(
                        url,
                        headers={"Authorization": f"Bearer {cloud_token}"},
                        json={
                            "messaging_product": "whatsapp",
                            "to": clean_to.lstrip("+"),
                            "type": "text",
                            "text": {"preview_url": False, "body": body.strip()[:4096]},
                        },
                    )
                if resp.status_code >= 400:
                    return ChannelDeliveryResult(
                        delivered=False,
                        provider="whatsapp_cloud",
                        channel="whatsapp",
                        configured=True,
                        error=f"WhatsApp Cloud returned HTTP {resp.status_code}.",
                    )
                data = resp.json() if resp.content else {}
                msgs = data.get("messages") or []
                msg_id = msgs[0].get("id") if msgs and isinstance(msgs[0], dict) else "wa-cloud-sent"
                return ChannelDeliveryResult(
                    delivered=True,
                    provider="whatsapp_cloud",
                    channel="whatsapp",
                    configured=True,
                    external_message_id=str(msg_id),
                )
            except Exception as exc:
                return ChannelDeliveryResult(
                    delivered=False,
                    provider="whatsapp_cloud",
                    channel="whatsapp",
                    configured=True,
                    error=sanitize_broker_error_message(f"WhatsApp Cloud error: {type(exc).__name__}"),
                )

        sid = (settings.TWILIO_ACCOUNT_SID or "").strip()
        token = (settings.TWILIO_AUTH_TOKEN or "").strip()
        wa_from = (settings.TWILIO_WHATSAPP_FROM or "").strip()
        if sid and token and wa_from:
            if not clean_to:
                return ChannelDeliveryResult(
                    delivered=False,
                    provider="twilio_whatsapp",
                    channel="whatsapp",
                    configured=True,
                    error="Recipient phone number is missing.",
                )
            formatted_from = wa_from if wa_from.startswith("whatsapp:") else f"whatsapp:{wa_from}"
            formatted_to = clean_to if clean_to.startswith("whatsapp:") else f"whatsapp:{clean_to}"
            url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
            try:
                with httpx.Client(timeout=15.0, transport=self._transport) as client:
                    resp = client.post(
                        url,
                        auth=(sid, token),
                        data={"From": formatted_from, "To": formatted_to, "Body": body.strip()[:1600]},
                    )
                if resp.status_code >= 400:
                    return ChannelDeliveryResult(
                        delivered=False,
                        provider="twilio_whatsapp",
                        channel="whatsapp",
                        configured=True,
                        error=f"Twilio WhatsApp returned HTTP {resp.status_code}.",
                    )
                data = resp.json() if resp.content else {}
                return ChannelDeliveryResult(
                    delivered=True,
                    provider="twilio_whatsapp",
                    channel="whatsapp",
                    configured=True,
                    external_message_id=str(data.get("sid") or "twilio-wa-sent"),
                )
            except Exception as exc:
                return ChannelDeliveryResult(
                    delivered=False,
                    provider="twilio_whatsapp",
                    channel="whatsapp",
                    configured=True,
                    error=sanitize_broker_error_message(f"Twilio WhatsApp error: {type(exc).__name__}"),
                )

        return ChannelDeliveryResult(
            delivered=False,
            provider="whatsapp",
            channel="whatsapp",
            configured=False,
            error="WhatsApp provider credentials are not configured.",
        )


def dispatch_external_channel_message(
    *,
    channel: str,
    to_email: Optional[str] = None,
    to_phone: Optional[str] = None,
    subject: str,
    body: str,
    ics_content: Optional[str] = None,
    transport: Optional[httpx.BaseTransport] = None,
    smtp_factory: Optional[Callable[..., Any]] = None,
) -> ChannelDeliveryResult:
    """Route an outbound message cleanly to SMTP Email, Twilio SMS, or WhatsApp."""
    clean = (channel or "").strip().lower()
    if clean == "email":
        return SmtpEmailChannelProvider(smtp_factory=smtp_factory).send(
            to_email=to_email or "",
            subject=subject,
            body=body,
            ics_content=ics_content,
        )
    if clean == "sms":
        return TwilioSmsChannelProvider(transport=transport).send(
            to_phone=to_phone or "",
            body=body,
        )
    if clean == "whatsapp":
        return WhatsAppChannelProvider(transport=transport).send(
            to_phone=to_phone or "",
            body=body,
        )
    return ChannelDeliveryResult(
        delivered=False,
        provider="unknown",
        channel=clean,
        configured=False,
        error=f"Unsupported external notification channel '{clean}'.",
    )


def send_viewing_external_reminder(
    db: Session,
    rem: Any,
    viewing: PropertyViewing,
    *,
    transport: Optional[httpx.BaseTransport] = None,
    smtp_factory: Optional[Callable[..., Any]] = None,
) -> ChannelDeliveryResult:
    user = db.get(User, rem.recipient_user_id) if getattr(rem, "recipient_user_id", None) else None
    prop = db.get(Property, viewing.property_id)
    prop_title = prop.title if prop else f"Property #{viewing.property_id}"
    subject = f"Upcoming Property Viewing: {prop_title}"
    body = (
        f"Reminder: Viewing #{viewing.id} for {prop_title} is scheduled on "
        f"{viewing.preferred_date_str} at {viewing.preferred_time_str} ({viewing.timezone_name})."
    )
    ics = build_viewing_ics_invite(viewing, property_title=prop_title) if rem.channel == "email" else None
    return dispatch_external_channel_message(
        channel=rem.channel,
        to_email=user.email if user else None,
        to_phone=user.phone if user else None,
        subject=subject,
        body=body,
        ics_content=ics,
        transport=transport,
        smtp_factory=smtp_factory,
    )


def send_followup_external_reminder(
    db: Session,
    rem: Any,
    task: BrokerFollowupTask,
    *,
    transport: Optional[httpx.BaseTransport] = None,
    smtp_factory: Optional[Callable[..., Any]] = None,
) -> ChannelDeliveryResult:
    user = db.get(User, rem.recipient_user_id) if getattr(rem, "recipient_user_id", None) else None
    subject = f"Follow-up Due: {task.title}"
    body = (
        f"Follow-up task #{task.id} ({task.priority}) for client {task.client_reference} is due. "
        f"{task.description or ''}"
    ).strip()
    return dispatch_external_channel_message(
        channel=rem.channel,
        to_email=user.email if user else None,
        to_phone=user.phone if user else None,
        subject=subject,
        body=body,
        transport=transport,
        smtp_factory=smtp_factory,
    )
