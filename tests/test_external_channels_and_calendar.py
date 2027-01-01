"""Tests for external SMTP Email, Twilio SMS, WhatsApp, Google Calendar & .ics providers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import Property, PropertyStatus, Role, User
from app.owner_manager_models import (
    BrokerFollowupReminder,
    PropertyEnquiry,
    PropertyListing,
    PropertyViewing,
    ViewingCalendarEvent,
    ViewingReminder,
    utc_now,
)
from app.security import create_token, hash_password
from app.services.calendar_service import (
    GoogleCalendarAdapter,
    build_viewing_ics_invite,
    resolve_calendar_adapter,
    upsert_viewing_calendar_event,
)
from app.services.followup_manager import (
    create_followup_task,
    process_due_followup_reminders,
    send_followup_task_message,
)
from app.services.notification_channels import (
    SmtpEmailChannelProvider,
    TwilioSmsChannelProvider,
    WhatsAppChannelProvider,
)
from app.services.viewing_scheduler import create_viewing_request, process_due_viewing_reminders


@pytest.fixture()
def ext_ctx():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSession()

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {"client": client, "db": db}

    app.dependency_overrides.clear()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def _hdr(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user.id, user.role.value)}"}


def _seed(db):
    owner = User(
        name="Ext Owner",
        email="ext.owner@prop.ae",
        phone="+971501112233",
        password_hash=hash_password("Pass!123"),
        role=Role.owner,
    )
    buyer = User(
        name="Ext Buyer",
        email="ext.buyer@prop.ae",
        phone="+971509998877",
        password_hash=hash_password("Pass!123"),
        role=Role.tenant,
    )
    db.add_all([owner, buyer])
    db.flush()

    prop = Property(
        title="Creek Harbour Residence",
        property_type="apartment",
        area="Dubai Creek Harbour",
        bedrooms=2,
        rent_amount=140000,
        listing_type="rent",
        currency="AED",
        status=PropertyStatus.available,
        owner_id=owner.id,
        is_published=True,
    )
    db.add(prop)
    db.flush()

    listing = PropertyListing(
        property_id=prop.id,
        owner_id=owner.id,
        purpose="rent",
        status="active",
        title="Creek Harbour 2BR",
        asking_price=140000,
        currency="AED",
        published_at=utc_now(),
    )
    db.add(listing)
    db.flush()

    enq = PropertyEnquiry(
        listing_id=listing.id,
        property_id=prop.id,
        owner_id=owner.id,
        broker_id=None,
        user_id=buyer.id,
        enquiry_type="info",
        message="Interested in viewing this weekend.",
        status="new",
    )
    db.add(enq)
    db.commit()
    return {"owner": owner, "buyer": buyer, "prop": prop, "listing": listing, "enq": enq}


def test_smtp_twilio_whatsapp_providers_and_unconfigured_fail_closed(monkeypatch):
    # 1. Unconfigured returns configured=False, delivered=False
    monkeypatch.setattr(settings, "SMTP_HOST", None)
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", None)
    monkeypatch.setattr(settings, "WHATSAPP_CLOUD_ACCESS_TOKEN", None)
    assert SmtpEmailChannelProvider().send(to_email="a@b.com", subject="Hi", body="Test").configured is False
    assert TwilioSmsChannelProvider().send(to_phone="+971500000000", body="Test").configured is False
    assert WhatsAppChannelProvider().send(to_phone="+971500000000", body="Test").configured is False

    # 2. SMTP configured + .ics attachment
    sent_msgs = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=15):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def starttls(self):
            pass

        def login(self, _u, _p):
            pass

        def send_message(self, msg):
            sent_msgs.append(msg)

    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "noreply@propverse.ai")
    smtp_res = SmtpEmailChannelProvider(smtp_factory=_FakeSMTP).send(
        to_email="buyer@example.com",
        subject="Viewing Confirmed",
        body="See attached invite",
        ics_content="BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n",
    )
    assert smtp_res.delivered is True
    assert len(sent_msgs) == 1
    assert any(p.get_filename() == "viewing_invite.ics" for p in sent_msgs[0].walk())

    # 3. Twilio SMS over MockTransport
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "tok123")
    monkeypatch.setattr(settings, "TWILIO_FROM_PHONE", "+15550001111")
    sms_res = TwilioSmsChannelProvider(
        transport=httpx.MockTransport(lambda req: httpx.Response(201, json={"sid": "SM999"}))
    ).send(to_phone="+971509998877", body="Hello SMS")
    assert sms_res.delivered is True
    assert sms_res.external_message_id == "SM999"

    # 4. Meta WhatsApp Cloud over MockTransport
    monkeypatch.setattr(settings, "WHATSAPP_CLOUD_ACCESS_TOKEN", "wa_tok")
    monkeypatch.setattr(settings, "WHATSAPP_CLOUD_PHONE_NUMBER_ID", "123456")
    wa_res = WhatsAppChannelProvider(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"messages": [{"id": "wamid.1"}]}))
    ).send(to_phone="+971509998877", body="Hello WhatsApp")
    assert wa_res.delivered is True
    assert wa_res.provider == "whatsapp_cloud"
    assert wa_res.external_message_id == "wamid.1"


def test_followup_send_message_and_reminder_external_dispatch(ext_ctx, monkeypatch):
    c: TestClient = ext_ctx["client"]
    db = ext_ctx["db"]
    d = _seed(db)

    task, _ = create_followup_task(
        db,
        owner_id=d["owner"].id,
        handler_role="owner",
        property_id=d["prop"].id,
        enquiry_id=d["enq"].id,
        client_reference=f"user-{d['buyer'].id}",
        task_type="NEW_ENQUIRY_RESPONSE",
        title="Contact buyer via SMS",
    )

    # Unconfigured returns 501 fail-closed
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", None)
    r_501 = c.post(
        f"/api/v1/owner/followups/{task.id}/send-message",
        headers=_hdr(d["owner"]),
        json={"channel": "sms"},
    )
    assert r_501.status_code == 501
    assert r_501.json()["sent"] is False

    # Configured Twilio SMS sends & updates enquiry to contacted + last_contact_at
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC_TEST")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "AUTH_TEST")
    monkeypatch.setattr(settings, "TWILIO_FROM_PHONE", "+15551230000")
    code, body = send_followup_task_message(
        db,
        task_id=task.id,
        actor_user=d["owner"],
        channel="sms",
        message_override="Hello from Propverse Owner!",
        transport=httpx.MockTransport(lambda req: httpx.Response(201, json={"sid": "SM_TEST_1"})),
    )
    assert code == 200
    assert body["sent"] is True
    assert body["external_message_id"] == "SM_TEST_1"
    db.refresh(d["enq"])
    assert d["enq"].status == "contacted"

    # Follow-up reminder due via SMTP auto-dispatches cleanly without passing manual external_sender
    rem = db.query(BrokerFollowupReminder).filter_by(task_id=task.id).first()
    assert rem is not None
    rem.delivery_status = "pending"
    rem.channel = "email"
    rem.scheduled_at = utc_now() - timedelta(minutes=2)
    rem.next_attempt_at = utc_now() - timedelta(minutes=2)
    db.commit()

    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "alerts@propverse.ai")
    with pytest.MonkeyPatch.context() as mp:
        class _DummySMTP:
            def __init__(self, *_a, **_k): pass
            def __enter__(self): return self
            def __exit__(self, *_a): return False
            def starttls(self): pass
            def login(self, *_a): pass
            def send_message(self, _m): pass

        mp.setattr("smtplib.SMTP", _DummySMTP)
        stats = process_due_followup_reminders(db)
        assert stats["delivered"] == 1


def test_google_calendar_adapter_and_ics_export(ext_ctx, monkeypatch):
    c: TestClient = ext_ctx["client"]
    db = ext_ctx["db"]
    d = _seed(db)

    # Create & confirm an Owner viewing + test GoogleCalendarAdapter via MockTransport
    v = create_viewing_request(
        db,
        actor_user=d["owner"],
        property_id=d["prop"].id,
        client_user_id=d["buyer"].id,
        preferred_date="2027-03-10",
        preferred_time="11:00",
    )

    calls = []

    def _gcal_handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        if "oauth2.googleapis.com/token" in str(request.url):
            return httpx.Response(200, json={"access_token": "fresh-google-token"})
        if request.url.path.endswith("/freeBusy"):
            return httpx.Response(200, json={"calendars": {"primary": {"busy": []}}})
        if request.method == "POST" and request.url.path.endswith("/events"):
            return httpx.Response(200, json={"id": "gcal_ev_1001"})
        if request.method == "DELETE" and "/events/gcal_ev_1001" in request.url.path:
            return httpx.Response(204)
        return httpx.Response(404)

    adapter = GoogleCalendarAdapter(
        refresh_token="ref_tok",
        client_id="cid",
        client_secret="csec",
        transport=httpx.MockTransport(_gcal_handler),
    )

    chk = adapter.check_conflicts(
        broker_id=d["owner"].id,
        owner_id=d["owner"].id,
        start_utc=v.scheduled_start_at,
        end_utc=v.scheduled_end_at,
    )
    assert chk.availability_status == "AVAILABLE"

    cal_row = upsert_viewing_calendar_event(
        db,
        v,
        event_title=f"Viewing - {d['prop'].title}",
        calendar_adapter=adapter,
    )
    assert cal_row.provider == "google"
    assert cal_row.integration_status == "synced"
    assert cal_row.external_event_id == "gcal_ev_1001"

    # resolve_calendar_adapter activates GoogleCalendarAdapter only when enabled + creds present
    monkeypatch.setattr(settings, "CALENDAR_PROVIDER", "google")
    monkeypatch.setattr(settings, "CALENDAR_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_ACCESS_TOKEN", "tok-direct")
    assert isinstance(resolve_calendar_adapter(), GoogleCalendarAdapter)

    # Cancel deletes remote Google event cleanly
    cancel_res = adapter.cancel_event(idempotency_key="k1", external_event_id="gcal_ev_1001")
    assert cancel_res.integration_status == "cancelled"

    # Export RFC 5545 .ics via Owner API endpoint
    r_ics = c.get(f"/api/v1/owner/viewings/{v.id}/calendar.ics", headers=_hdr(d["owner"]))
    assert r_ics.status_code == 200
    assert "BEGIN:VCALENDAR" in r_ics.text
    assert "BEGIN:VEVENT" in r_ics.text
    assert "Creek Harbour Residence" in r_ics.text
