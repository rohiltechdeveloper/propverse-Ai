from datetime import date, datetime
from pydantic import BaseModel, EmailStr, Field
from app.models import ManagementAuthority, PropertyStatus, Role


# ---------- Auth / Users ----------
class RegisterIn(BaseModel):
    name: str = Field(min_length=1)
    email: EmailStr
    phone: str | None = None
    password: str = Field(min_length=6)


class RegisterProviderIn(RegisterIn):
    service_type: str


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    name: str
    email: EmailStr
    phone: str | None
    role: Role
    service_type: str | None = None
    model_config = {"from_attributes": True}


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class ProfileUpdateIn(BaseModel):
    name: str | None = None
    phone: str | None = None


class PasswordChangeIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6)


# ---------- Properties ----------
class PropertyIn(BaseModel):
    title: str
    property_type: str
    area: str
    address: str | None = None
    bedrooms: int = 0
    rent_amount: float = 0
    status: PropertyStatus = PropertyStatus.available
    owner_id: int | None = None
    manager_id: int | None = None
    management_authority: ManagementAuthority = ManagementAuthority.owner
    listing_type: str = "rent"
    sale_price: float | None = None
    currency: str = "AED"
    budget_period: str | None = None
    bathrooms: int | None = None
    area_sqft: float | None = None
    furnishing: str | None = None
    parking_spaces: int | None = None
    amenities_json: list[str] | None = None
    land_use_category: str | None = None
    is_published: bool = True


class PropertyUpdateIn(BaseModel):
    title: str | None = None
    property_type: str | None = None
    area: str | None = None
    address: str | None = None
    bedrooms: int | None = None
    rent_amount: float | None = None
    status: PropertyStatus | None = None
    owner_id: int | None = None
    manager_id: int | None = None
    management_authority: ManagementAuthority | None = None
    listing_type: str | None = None
    sale_price: float | None = None
    currency: str | None = None
    budget_period: str | None = None
    bathrooms: int | None = None
    area_sqft: float | None = None
    furnishing: str | None = None
    parking_spaces: int | None = None
    amenities_json: list[str] | None = None
    land_use_category: str | None = None
    is_published: bool | None = None


class PropertyOut(PropertyIn):
    id: int
    model_config = {"from_attributes": True}


# ---------- Units ----------
class UnitIn(BaseModel):
    property_id: int
    unit_number: str
    floor: int | None = None


class UnitOut(UnitIn):
    id: int
    model_config = {"from_attributes": True}


# ---------- Leases ----------
class LeaseIn(BaseModel):
    unit_id: int
    tenant_id: int
    start_date: date
    end_date: date
    rent_amount: float
    ejari_number: str | None = None


class LeaseOut(LeaseIn):
    id: int
    is_active: bool
    model_config = {"from_attributes": True}


# ---------- Payments ----------
class PaymentOut(BaseModel):
    id: int
    lease_id: int
    amount: float
    due_date: date
    paid_date: date | None
    status: str
    model_config = {"from_attributes": True}


# ---------- Bookings (maintenance requests) ----------
class MaintenanceIn(BaseModel):
    property_id: int | None = None
    title: str = Field(min_length=1)
    description: str | None = None
    priority: str = "normal"
    service_type: str = "general"
    address: str | None = None
    scheduled_date: date | None = None
    time_slot: str | None = None


class MaintenanceOut(MaintenanceIn):
    id: int
    raised_by: int
    status: str
    assigned_to: int | None = None
    provider_name: str | None = None
    provider_phone: str | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    rating: int | None = None
    review: str | None = None
    created_at: datetime
    model_config = {"from_attributes": True}


class AvailableJobOut(BaseModel):
    """What a provider sees BEFORE accepting: no address, no contact details."""
    id: int
    title: str
    description: str | None = None
    priority: str
    service_type: str
    scheduled_date: date | None = None
    time_slot: str | None = None
    status: str
    created_at: datetime
    model_config = {"from_attributes": True}


class RatingIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    review: str | None = None
