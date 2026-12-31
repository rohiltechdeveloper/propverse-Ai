"""Optional, injectable in-memory notification abstraction for PropVerse AI."""

from datetime import datetime, timezone
from typing import Any, Literal, Mapping, Optional, Protocol

from pydantic import BaseModel, ConfigDict, Field

from services.in_memory_store import (
    InMemoryOperationsState,
    get_shared_operations_store,
)

NotificationDeliveryStatus = Literal["sent", "skipped_no_provider", "failed"]


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class NotificationDeliveryRecord(BaseModel):
    """Structured record of an attempted or skipped notification."""

    model_config = ConfigDict(str_strip_whitespace=True)

    notification_id: str = Field(..., min_length=1)
    recipient_id: str = Field(..., min_length=1)
    channel: Optional[str] = None
    subject: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    status: NotificationDeliveryStatus
    provider_name: Optional[str] = None
    sent_at: Optional[str] = None
    error: Optional[str] = None
    in_memory_only: Literal[True] = True


class NotificationProvider(Protocol):
    """Protocol for injectable external or test notification providers."""

    def send(
        self,
        *,
        recipient_id: str,
        channel: Optional[str],
        subject: str,
        message: str,
        metadata: Mapping[str, Any],
    ) -> None:
        """Deliver a notification payload or raise on failure."""


class InMemoryNotificationProvider:
    """Test/prototype in-memory notification provider recording deliveries without real SMS/email."""

    def __init__(
        self,
        *,
        provider_name: str = "in_memory_mock",
        fail_on_recipient: Optional[str] = None,
    ) -> None:
        self.provider_name = provider_name
        self.fail_on_recipient = fail_on_recipient
        self.sent_payloads: list[dict[str, Any]] = []

    def send(
        self,
        *,
        recipient_id: str,
        channel: Optional[str],
        subject: str,
        message: str,
        metadata: Mapping[str, Any],
    ) -> None:
        if self.fail_on_recipient and recipient_id == self.fail_on_recipient:
            raise RuntimeError(
                f"Simulated notification failure for recipient '{recipient_id}'."
            )
        self.sent_payloads.append(
            {
                "recipient_id": recipient_id,
                "channel": channel,
                "subject": subject,
                "message": message,
                "metadata": dict(metadata),
            }
        )


class NotificationService:
    """Coordinates optional notification dispatch without fabricating deliveries."""

    def __init__(
        self,
        *,
        provider: Optional[NotificationProvider] = None,
        store: Optional[InMemoryOperationsState] = None,
    ) -> None:
        self._provider = provider
        self._store = store if store is not None else get_shared_operations_store()

    def notify(
        self,
        *,
        recipient_id: str,
        subject: str,
        message: str,
        channel: Optional[str] = None,
        metadata: Optional[Mapping[str, Any]] = None,
        timestamp: Optional[str] = None,
    ) -> NotificationDeliveryRecord:
        """Attempt notification delivery if a provider is configured; otherwise record skipped."""
        clean_recipient = recipient_id.strip()
        clean_subject = subject.strip()
        clean_message = message.strip()
        clean_channel = channel.strip() if isinstance(channel, str) and channel.strip() else None
        payload_meta = dict(metadata) if metadata is not None else {}

        notification_id = self._store.next_notification_id()

        if self._provider is None:
            record = NotificationDeliveryRecord(
                notification_id=notification_id,
                recipient_id=clean_recipient,
                channel=clean_channel,
                subject=clean_subject,
                message=clean_message,
                metadata=payload_meta,
                status="skipped_no_provider",
                provider_name=None,
                sent_at=None,
                error=None,
            )
        else:
            provider_name = getattr(
                self._provider, "provider_name", type(self._provider).__name__
            )
            try:
                self._provider.send(
                    recipient_id=clean_recipient,
                    channel=clean_channel,
                    subject=clean_subject,
                    message=clean_message,
                    metadata=payload_meta,
                )
                record = NotificationDeliveryRecord(
                    notification_id=notification_id,
                    recipient_id=clean_recipient,
                    channel=clean_channel,
                    subject=clean_subject,
                    message=clean_message,
                    metadata=payload_meta,
                    status="sent",
                    provider_name=str(provider_name),
                    sent_at=timestamp or _utc_iso_now(),
                    error=None,
                )
            except Exception as exc:
                record = NotificationDeliveryRecord(
                    notification_id=notification_id,
                    recipient_id=clean_recipient,
                    channel=clean_channel,
                    subject=clean_subject,
                    message=clean_message,
                    metadata=payload_meta,
                    status="failed",
                    provider_name=str(provider_name),
                    sent_at=None,
                    error=str(exc),
                )

        with self._store.lock:
            self._store.notifications.append(record)
        return record

    def list_notifications(self) -> list[NotificationDeliveryRecord]:
        with self._store.lock:
            return [item.model_copy(deep=True) for item in self._store.notifications]
