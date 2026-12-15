"""New tables only; existing tables stay as they are."""
from sqlalchemy import ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ProProfile(Base):
    __tablename__ = "pro_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class JobExtra(Base):
    __tablename__ = "job_extras"
    booking_id: Mapped[int] = mapped_column(
        ForeignKey("maintenance_requests.id"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)