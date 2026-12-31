import enum
from datetime import datetime, date
from sqlalchemy import (String, Integer, Numeric, Date, DateTime, Text,
                        ForeignKey, Enum, Boolean, JSON)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class Role(str, enum.Enum):
    super_admin = "super_admin"
    admin = "admin"
    manager = "manager"
    owner = "owner"
    tenant = "tenant"          # buyer / tenant user
    agent = "agent"
    broker = "broker"
    service_provider = "service_provider"


class PropertyStatus(str, enum.Enum):
    available = "available"
    rented = "rented"
    maintenance = "maintenance"


class ManagementAuthority(str, enum.Enum):
    owner = "owner"
    manager = "manager"


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(150), unique=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(30))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.tenant)
    service_type: Mapped[str | None] = mapped_column(String(255))   # providers only (matches DB VARCHAR(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Property(Base):
    __tablename__ = "properties"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    property_type: Mapped[str] = mapped_column(String(50))
    area: Mapped[str] = mapped_column(String(100))
    address: Mapped[str | None] = mapped_column(Text)
    bedrooms: Mapped[int] = mapped_column(Integer, default=0)
    rent_amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)  # AED
    status: Mapped[PropertyStatus] = mapped_column(
        Enum(PropertyStatus), default=PropertyStatus.available)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    management_authority: Mapped[ManagementAuthority] = mapped_column(
        Enum(ManagementAuthority),
        nullable=False,
        default=ManagementAuthority.owner,
        server_default="owner",
    )
    listing_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="rent", server_default="rent"
    )
    sale_price: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str] = mapped_column(
        String(8), nullable=False, default="AED", server_default="AED"
    )
    budget_period: Mapped[str | None] = mapped_column(String(20), nullable=True)
    bathrooms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    area_sqft: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    furnishing: Mapped[str | None] = mapped_column(String(30), nullable=True)
    parking_spaces: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amenities_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    land_use_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    is_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    units = relationship("Unit", back_populates="property", cascade="all, delete")


class Unit(Base):
    __tablename__ = "units"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id"))
    unit_number: Mapped[str] = mapped_column(String(30))
    floor: Mapped[int | None] = mapped_column(Integer)
    property = relationship("Property", back_populates="units")


class Lease(Base):
    __tablename__ = "leases"
    id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"))
    tenant_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    rent_amount: Mapped[float] = mapped_column(Numeric(12, 2))
    ejari_number: Mapped[str | None] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    lease_id: Mapped[int] = mapped_column(ForeignKey("leases.id"))
    amount: Mapped[float] = mapped_column(Numeric(12, 2))
    due_date: Mapped[date] = mapped_column(Date)
    paid_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending/paid/overdue


class MaintenanceRequest(Base):
    """A service booking: customer -> provider job."""
    __tablename__ = "maintenance_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int | None] = mapped_column(ForeignKey("properties.id"))
    raised_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    service_type: Mapped[str] = mapped_column(String(50), default="general")
    address: Mapped[str | None] = mapped_column(String(300))
    scheduled_date: Mapped[date | None] = mapped_column(Date)
    time_slot: Mapped[str | None] = mapped_column(String(20))
    # open / assigned / in_progress / completed / cancelled
    status: Mapped[str] = mapped_column(String(20), default="open")
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    rating: Mapped[int | None] = mapped_column(Integer)
    review: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    provider = relationship("User", foreign_keys="MaintenanceRequest.assigned_to",
                            lazy="joined")
    customer = relationship("User", foreign_keys="MaintenanceRequest.raised_by",
                            lazy="joined")

    @property
    def provider_name(self):
        return self.provider.name if self.provider else None

    @property
    def provider_phone(self):
        return self.provider.phone if self.provider else None

    @property
    def customer_name(self):
        return self.customer.name if self.customer else None

    @property
    def customer_phone(self):
        return self.customer.phone if self.customer else None


class AIConversation(Base):
    __tablename__ = "ai_conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
