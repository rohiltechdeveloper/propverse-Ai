"""Calendar integration abstraction and internal record persistence for Property Viewings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Protocol

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.owner_manager_models import PropertyViewing, ViewingCalendarEvent, utc_now
from app.services.broker_events import sanitize_broker_error_message


@dataclass(frozen=True)
class CalendarConflictCheck:
    availability_status: str  # AVAILABLE | UNAVAILABLE | AVAILABILITY_UNKNOWN
    conflicts: tuple[str, ...] = ()
    detail: Optional[str] = None


@dataclass(frozen=True)
class CalendarSyncResult:
    provider: str
    integration_status: str  # internal_only | synced | pending_provider_config | cancelled | failed
    external_event_id: Optional[str] = None
    error: Optional[str] = None


class CalendarProviderAdapter(Protocol):
    """Pluggable interface for Google Calendar / Outlook / Internal viewing calendars."""

    provider_name: str

    def check_conflicts(
        self,
        *,
        broker_id: int,
        owner_id: Optional[int],
        start_utc: datetime,
        end_utc: datetime,
    ) -> CalendarConflictCheck: ...

    def upsert_event(
        self,
        *,
        idempotency_key: str,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        timezone_name: str,
        existing_external_event_id: Optional[str] = None,
    ) -> CalendarSyncResult: ...

    def cancel_event(
        self,
        *,
        idempotency_key: str,
        external_event_id: Optional[str],
    ) -> CalendarSyncResult: ...


class InternalCalendarAdapter:
    """Maintains viewing calendar records internally without external provider claims."""

    provider_name = "internal"

    def check_conflicts(
        self,
        *,
        broker_id: int,
        owner_id: Optional[int],
        start_utc: datetime,
        end_utc: datetime,
    ) -> CalendarConflictCheck:
        return CalendarConflictCheck(availability_status="AVAILABLE")

    def upsert_event(
        self,
        *,
        idempotency_key: str,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        timezone_name: str,
        existing_external_event_id: Optional[str] = None,
    ) -> CalendarSyncResult:
        return CalendarSyncResult(
            provider="internal",
            integration_status="internal_only",
            external_event_id=None,
        )

    def cancel_event(
        self,
        *,
        idempotency_key: str,
        external_event_id: Optional[str],
    ) -> CalendarSyncResult:
        return CalendarSyncResult(
            provider="internal",
            integration_status="cancelled",
            external_event_id=None,
        )


class UnconfiguredExternalCalendarAdapter:
    """Safe placeholder when google/outlook is configured in env without live OAuth credentials."""

    def __init__(self, provider_name: str) -> None:
        self.provider_name = provider_name

    def check_conflicts(
        self,
        *,
        broker_id: int,
        owner_id: Optional[int],
        start_utc: datetime,
        end_utc: datetime,
    ) -> CalendarConflictCheck:
        return CalendarConflictCheck(
            availability_status="AVAILABILITY_UNKNOWN",
            detail=(
                f"External calendar provider '{self.provider_name}' is not configured/connected; "
                "external busy slots cannot be verified."
            ),
        )

    def upsert_event(
        self,
        *,
        idempotency_key: str,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        timezone_name: str,
        existing_external_event_id: Optional[str] = None,
    ) -> CalendarSyncResult:
        return CalendarSyncResult(
            provider=self.provider_name,
            integration_status="pending_provider_config",
            external_event_id=None,
            error=(
                f"External calendar provider '{self.provider_name}' credentials are not configured; "
                "maintained internal record only."
            ),
        )

    def cancel_event(
        self,
        *,
        idempotency_key: str,
        external_event_id: Optional[str],
    ) -> CalendarSyncResult:
        return CalendarSyncResult(
            provider=self.provider_name,
            integration_status="cancelled",
            external_event_id=existing_if_set(external_event_id),
        )


def existing_if_set(val: Optional[str]) -> Optional[str]:
    return val if val else None


class GoogleCalendarAdapter:
    """Real Google Calendar v3 REST adapter (FreeBusy conflict checks + Event upsert/delete)."""

    provider_name = "google"

    def __init__(
        self,
        *,
        calendar_id: Optional[str] = None,
        access_token: Optional[str] = None,
        refresh_token: Optional[str] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._calendar_id = (calendar_id or settings.GOOGLE_CALENDAR_ID or "primary").strip()
        self._access_token = (access_token if access_token is not None else (settings.GOOGLE_CALENDAR_ACCESS_TOKEN or "")).strip()
        self._refresh_token = (refresh_token if refresh_token is not None else (settings.GOOGLE_CALENDAR_REFRESH_TOKEN or "")).strip()
        self._client_id = (client_id if client_id is not None else (settings.GOOGLE_CALENDAR_CLIENT_ID or "")).strip()
        self._client_secret = (client_secret if client_secret is not None else (settings.GOOGLE_CALENDAR_CLIENT_SECRET or "")).strip()
        self._transport = transport

    def _resolve_bearer_token(self) -> Optional[str]:
        if self._access_token:
            return self._access_token
        if self._refresh_token and self._client_id and self._client_secret:
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                resp = client.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "client_id": self._client_id,
                        "client_secret": self._client_secret,
                        "refresh_token": self._refresh_token,
                        "grant_type": "refresh_token",
                    },
                )
            if resp.status_code < 400:
                tok = (resp.json() or {}).get("access_token")
                if isinstance(tok, str) and tok.strip():
                    self._access_token = tok.strip()
                    return self._access_token
        return None

    @staticmethod
    def _iso_utc(dt: datetime) -> str:
        aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return aware.isoformat().replace("+00:00", "Z")

    def check_conflicts(
        self,
        *,
        broker_id: int,
        owner_id: Optional[int],
        start_utc: datetime,
        end_utc: datetime,
    ) -> CalendarConflictCheck:
        try:
            tok = self._resolve_bearer_token()
            if not tok:
                return CalendarConflictCheck(
                    availability_status="AVAILABILITY_UNKNOWN",
                    detail="Google Calendar OAuth token unavailable.",
                )
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                resp = client.post(
                    "https://www.googleapis.com/calendar/v3/freeBusy",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={
                        "timeMin": self._iso_utc(start_utc),
                        "timeMax": self._iso_utc(end_utc),
                        "items": [{"id": self._calendar_id}],
                    },
                )
            if resp.status_code >= 400:
                return CalendarConflictCheck(
                    availability_status="AVAILABILITY_UNKNOWN",
                    detail=f"Google FreeBusy HTTP {resp.status_code}.",
                )
            busy = (
                ((resp.json() or {}).get("calendars") or {})
                .get(self._calendar_id, {})
                .get("busy", [])
            )
            if busy:
                return CalendarConflictCheck(
                    availability_status="UNAVAILABLE",
                    conflicts=tuple(
                        f"{b.get('start', '?')}..{b.get('end', '?')}" for b in busy if isinstance(b, dict)
                    ),
                    detail="External Google Calendar slot is busy.",
                )
            return CalendarConflictCheck(availability_status="AVAILABLE")
        except Exception as exc:
            return CalendarConflictCheck(
                availability_status="AVAILABILITY_UNKNOWN",
                detail=sanitize_broker_error_message(f"Google Calendar check error: {type(exc).__name__}"),
            )

    def upsert_event(
        self,
        *,
        idempotency_key: str,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        timezone_name: str,
        existing_external_event_id: Optional[str] = None,
    ) -> CalendarSyncResult:
        try:
            tok = self._resolve_bearer_token()
            if not tok:
                return CalendarSyncResult(
                    provider="google",
                    integration_status="pending_provider_config",
                    error="Google Calendar OAuth token unavailable.",
                )
            body = {
                "summary": title[:240],
                "start": {"dateTime": self._iso_utc(start_utc), "timeZone": timezone_name},
                "end": {"dateTime": self._iso_utc(end_utc), "timeZone": timezone_name},
                "extendedProperties": {"private": {"propverse_idempotency_key": idempotency_key[:120]}},
            }
            base = f"https://www.googleapis.com/calendar/v3/calendars/{self._calendar_id}/events"
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                if existing_external_event_id:
                    resp = client.patch(
                        f"{base}/{existing_external_event_id}",
                        headers={"Authorization": f"Bearer {tok}"},
                        json=body,
                    )
                else:
                    resp = client.post(
                        base,
                        headers={"Authorization": f"Bearer {tok}"},
                        json=body,
                    )
            if resp.status_code >= 400:
                return CalendarSyncResult(
                    provider="google",
                    integration_status="failed",
                    external_event_id=existing_external_event_id,
                    error=f"Google Calendar upsert returned HTTP {resp.status_code}.",
                )
            ev_id = (resp.json() or {}).get("id") or existing_external_event_id
            return CalendarSyncResult(
                provider="google",
                integration_status="synced",
                external_event_id=str(ev_id) if ev_id else None,
            )
        except Exception as exc:
            return CalendarSyncResult(
                provider="google",
                integration_status="failed",
                external_event_id=existing_external_event_id,
                error=sanitize_broker_error_message(f"Google Calendar upsert error: {type(exc).__name__}"),
            )

    def cancel_event(
        self,
        *,
        idempotency_key: str,
        external_event_id: Optional[str],
    ) -> CalendarSyncResult:
        if not external_event_id:
            return CalendarSyncResult(provider="google", integration_status="cancelled", external_event_id=None)
        try:
            tok = self._resolve_bearer_token()
            if not tok:
                return CalendarSyncResult(
                    provider="google",
                    integration_status="failed",
                    external_event_id=external_event_id,
                    error="Google Calendar OAuth token unavailable for cancel.",
                )
            url = f"https://www.googleapis.com/calendar/v3/calendars/{self._calendar_id}/events/{external_event_id}"
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                resp = client.delete(url, headers={"Authorization": f"Bearer {tok}"})
            if resp.status_code not in (200, 204, 404, 410):
                return CalendarSyncResult(
                    provider="google",
                    integration_status="failed",
                    external_event_id=external_event_id,
                    error=f"Google Calendar cancel returned HTTP {resp.status_code}.",
                )
            return CalendarSyncResult(
                provider="google",
                integration_status="cancelled",
                external_event_id=external_event_id,
            )
        except Exception as exc:
            return CalendarSyncResult(
                provider="google",
                integration_status="failed",
                external_event_id=external_event_id,
                error=sanitize_broker_error_message(f"Google Calendar cancel error: {type(exc).__name__}"),
            )


def _has_google_calendar_credentials() -> bool:
    if (settings.GOOGLE_CALENDAR_ACCESS_TOKEN or "").strip():
        return True
    return bool(
        (settings.GOOGLE_CALENDAR_REFRESH_TOKEN or "").strip()
        and (settings.GOOGLE_CALENDAR_CLIENT_ID or "").strip()
        and (settings.GOOGLE_CALENDAR_CLIENT_SECRET or "").strip()
    )


def build_viewing_ics_invite(
    viewing: PropertyViewing,
    *,
    property_title: Optional[str] = None,
) -> str:
    """Generate an RFC 5545 `.ics` calendar invite for any scheduled viewing."""
    if viewing.scheduled_start_at is None or viewing.scheduled_end_at is None:
        raise ValueError("Viewing must have scheduled start/end times to export .ics invite.")

    def _fmt(dt: datetime) -> str:
        aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return aware.strftime("%Y%m%dT%H%M%SZ")

    title = (property_title or f"Property #{viewing.property_id}").replace("\n", " ").strip()
    mode = (viewing.viewing_mode or "IN_PERSON").replace("_", " ").title()
    uid = f"propverse-viewing-{viewing.id}@propverse.ai"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Propverse AI//Property Viewing Scheduler//EN",
        "METHOD:REQUEST",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{_fmt(utc_now())}",
        f"DTSTART:{_fmt(viewing.scheduled_start_at)}",
        f"DTEND:{_fmt(viewing.scheduled_end_at)}",
        f"SUMMARY:Property Viewing - {title}",
        f"DESCRIPTION:{mode} viewing (#{viewing.id}) managed via {viewing.handler_role}.",
        f"STATUS:{'CANCELLED' if viewing.status == 'CANCELLED' else 'CONFIRMED'}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


def resolve_calendar_adapter(
    custom_adapter: Optional[CalendarProviderAdapter] = None,
) -> CalendarProviderAdapter:
    if custom_adapter is not None:
        return custom_adapter
    provider = (settings.CALENDAR_PROVIDER or "internal").strip().lower()
    if provider in {"internal", "none", ""}:
        return InternalCalendarAdapter()
    if not settings.CALENDAR_INTEGRATION_ENABLED:
        return UnconfiguredExternalCalendarAdapter(provider)
    if provider == "google" and _has_google_calendar_credentials():
        return GoogleCalendarAdapter()
    return UnconfiguredExternalCalendarAdapter(provider)


def upsert_viewing_calendar_event(
    db: Session,
    viewing: PropertyViewing,
    *,
    event_title: str,
    idempotency_key: Optional[str] = None,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> ViewingCalendarEvent:
    """Create or update an internal/external calendar entry idempotently."""
    if viewing.scheduled_start_at is None or viewing.scheduled_end_at is None:
        raise ValueError("Confirmed viewing must have scheduled_start_at and scheduled_end_at.")

    adapter = resolve_calendar_adapter(calendar_adapter)
    existing = (
        db.query(ViewingCalendarEvent)
        .filter(ViewingCalendarEvent.viewing_id == viewing.id)
        .first()
    )
    idem_key = (
        idempotency_key
        or (existing.idempotency_key if existing else f"vcal:{viewing.id}:{viewing.scheduled_start_at.isoformat()}")
    )

    sync_res = adapter.upsert_event(
        idempotency_key=idem_key,
        title=event_title[:240],
        start_utc=viewing.scheduled_start_at,
        end_utc=viewing.scheduled_end_at,
        timezone_name=viewing.timezone_name,
        existing_external_event_id=existing.external_event_id if existing else None,
    )

    now = utc_now()
    if existing is None:
        row = ViewingCalendarEvent(
            viewing_id=viewing.id,
            provider=sync_res.provider[:32],
            external_event_id=sync_res.external_event_id,
            integration_status=sync_res.integration_status[:36],
            idempotency_key=idem_key[:160],
            event_title=event_title[:240],
            start_at_utc=viewing.scheduled_start_at,
            end_at_utc=viewing.scheduled_end_at,
            timezone_name=viewing.timezone_name,
            last_error=sync_res.error[:500] if sync_res.error else None,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.flush()
        return row

    existing.provider = sync_res.provider[:32]
    existing.external_event_id = sync_res.external_event_id or existing.external_event_id
    existing.integration_status = sync_res.integration_status[:36]
    existing.event_title = event_title[:240]
    existing.start_at_utc = viewing.scheduled_start_at
    existing.end_at_utc = viewing.scheduled_end_at
    existing.timezone_name = viewing.timezone_name
    existing.last_error = sync_res.error[:500] if sync_res.error else None
    existing.updated_at = now
    db.flush()
    return existing


def cancel_viewing_calendar_event(
    db: Session,
    viewing_id: int,
    *,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> Optional[ViewingCalendarEvent]:
    existing = (
        db.query(ViewingCalendarEvent)
        .filter(ViewingCalendarEvent.viewing_id == viewing_id)
        .first()
    )
    if existing is None:
        return None
    adapter = resolve_calendar_adapter(calendar_adapter)
    sync_res = adapter.cancel_event(
        idempotency_key=f"{existing.idempotency_key}:cancel",
        external_event_id=existing.external_event_id,
    )
    existing.integration_status = "cancelled" if sync_res.integration_status != "failed" else "failed"
    existing.last_error = sync_res.error[:500] if sync_res.error else existing.last_error
    existing.updated_at = utc_now()
    db.flush()
    return existing


def serialize_calendar_event(row: Optional[ViewingCalendarEvent], *, viewing_id: int) -> dict:
    if row is None:
        provider = (settings.CALENDAR_PROVIDER or "internal").strip().lower()
        return {
            "viewing_id": viewing_id,
            "created": False,
            "provider": provider,
            "external_event_id": None,
            "integration_status": "not_scheduled",
            "message": "No calendar event created yet (created when viewing is confirmed).",
        }
    return {
        "viewing_id": row.viewing_id,
        "created": True,
        "id": row.id,
        "provider": row.provider,
        "external_event_id": row.external_event_id,
        "integration_status": row.integration_status,
        "idempotency_key": row.idempotency_key,
        "event_title": row.event_title,
        "start_at_utc": row.start_at_utc.isoformat() if row.start_at_utc else None,
        "end_at_utc": row.end_at_utc.isoformat() if row.end_at_utc else None,
        "timezone_name": row.timezone_name,
        "last_error": row.last_error,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
