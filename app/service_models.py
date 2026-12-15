from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint,
    inspect, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import User

_USER_ID = User.__table__.c.id  # works whatever your users table is named


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ServiceBooking(Base):
    """One service request: customer books, technician accepts and does the job.

    status:         pending -> accepted -> in_progress -> completed   (or cancelled)
    payment_status: unpaid | paid
    """

    __tablename__ = "service_bookings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey(_USER_ID), index=True)
    technician_id: Mapped[int | None] = mapped_column(ForeignKey(_USER_ID), nullable=True, index=True)

    service_type: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    issues: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list of issue tags
    address: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    payment_status: Mapped[str] = mapped_column(String(20), default="unpaid")
    payment_method: Mapped[str | None] = mapped_column(String(20), nullable=True)

    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TechnicianProfile(Base):
    """What a technician submits while registering (like a driver application)."""

    __tablename__ = "technician_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(_USER_ID), unique=True, index=True)
    skills: Mapped[str] = mapped_column(String(200))  # "plumbing,electrical"
    skill_details: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON per skill
    experience_years: Mapped[int] = mapped_column(Integer, default=0)
    service_area: Mapped[str] = mapped_column(String(200))
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    visit_fee: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    upi_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    verification_status: Mapped[str | None] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class TechnicianDocument(Base):
    """photo / id_proof / certificate uploaded by a technician."""

    __tablename__ = "technician_documents"
    __table_args__ = (UniqueConstraint("user_id", "kind", name="uq_tech_doc"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(_USER_ID), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(400))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class JobDecline(Base):
    """A technician declined this job request (it will not be offered to them again)."""

    __tablename__ = "service_job_declines"
    __table_args__ = (UniqueConstraint("booking_id", "user_id", name="uq_job_decline"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey(ServiceBooking.id), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(_USER_ID), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


def ensure_schema(engine) -> None:
    """Adds columns that are new in this version to tables created by an older version.
    (Base.metadata.create_all only creates missing tables, it never alters old ones.)"""
    insp = inspect(engine)
    for table in (ServiceBooking.__table__, TechnicianProfile.__table__):
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            ddl = col.type.compile(dialect=engine.dialect)
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl} NULL"))
            print(f"[services] added column {table.name}.{col.name}")
