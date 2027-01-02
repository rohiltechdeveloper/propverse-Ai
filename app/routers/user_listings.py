"""Any logged-in user can post a home or commercial space with photos."""
import io
import json
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import JSON, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, Session, mapped_column
from starlette.concurrency import run_in_threadpool

from app.database import Base, get_db
from app.deps import get_current_user
from app.models import Property, Role, User
from app.security import hash_password
from app.owner_manager_models import PropertyEnquiry, PropertyListing, utc_now

router = APIRouter(prefix="/api/v1", tags=["User listings"])
MAX_PHOTOS, MAX_BYTES = 5, 3 * 1024 * 1024  # MAX_BYTES: size of a saved file
MAX_UPLOAD = 10 * 1024 * 1024  # what a user may send; it is shrunk before saving


class ListingPhoto(Base):
    __tablename__ = "listing_photos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("property_listings.id", ondelete="CASCADE"), index=True)
    content_type: Mapped[str] = mapped_column(String(30))
    data: Mapped[bytes] = mapped_column(LargeBinary(MAX_BYTES))  # MEDIUMBLOB


class ListingExtra(Base):
    __tablename__ = "listing_extras"
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("property_listings.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)


class ListingDoc(Base):
    __tablename__ = "listing_docs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("property_listings.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # identity (private) | property
    content_type: Mapped[str] = mapped_column(String(30))
    data: Mapped[bytes] = mapped_column(LargeBinary(MAX_BYTES))


class PostIn(BaseModel):
    category: Literal["residential", "commercial"]
    property_type: str = Field(min_length=2, max_length=50)
    purpose: Literal["rent", "sale", "lease"]
    negotiable: bool = False
    show_price: bool = True
    posted_as: Literal["owner", "broker"] = "owner"
    license_no: Optional[str] = Field(None, max_length=80)
    details: dict = {}
    title: str = Field(min_length=2, max_length=200)
    area: str = Field(min_length=2, max_length=100)
    address: str = Field(min_length=2, max_length=300)
    price: float = Field(gt=0, lt=1_000_000_000)
    bedrooms: int = Field(0, ge=0, le=50)
    area_sqft: Optional[float] = Field(None, gt=0, lt=10_000_000)
    description: Optional[str] = Field(None, max_length=3000)


@router.post("/user-listings", status_code=201)
def post_listing(data: PostIn, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    if len(json.dumps(data.details)) > 4000:
        raise HTTPException(400, "Details too long")
    if data.posted_as == "broker" and not (data.license_no or "").strip():
        raise HTTPException(400, "Broker licence number is required")
    sale = data.purpose == "sale"
    prop = Property(
        title=data.title, property_type=data.property_type, area=data.area,
        address=data.address, bedrooms=data.bedrooms, area_sqft=data.area_sqft,
        land_use_category=data.category, listing_type=data.purpose,
        rent_amount=0 if sale else data.price,
        sale_price=data.price if sale else None, owner_id=user.id)
    db.add(prop)
    db.flush()
    row = PropertyListing(
        property_id=prop.id, owner_id=user.id, purpose=data.purpose,
        status="draft", title=data.title, description=data.description,
        asking_price=data.price)
    db.add(row)
    db.flush()
    db.add(ListingExtra(listing_id=row.id, data={
        "negotiable": data.negotiable, "show_price": data.show_price,
        "posted_as": data.posted_as, "license_no": data.license_no,
        "details": data.details}))
    db.commit()
    return {"id": row.id}


def own(db: Session, listing_id: int, user: User) -> PropertyListing:
    row = db.get(PropertyListing, listing_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(404, "Listing not found")
    return row


def shrink(raw: bytes, side: int, quality: int) -> bytes:
    """Rotate upright, resize and save as JPEG. This also removes GPS / metadata."""
    try:
        img = Image.open(io.BytesIO(raw))
        if img.width * img.height > 50_000_000:
            raise ValueError("image is too large")
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            flat = Image.new("RGB", img.size, "white")
            flat.paste(img, mask=img.getchannel("A"))
            img = flat
        else:
            img = img.convert("RGB")
        img.thumbnail((side, side))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=quality)
    except Exception:
        raise HTTPException(400, "This file is not a valid image")
    if out.tell() > MAX_BYTES:
        raise HTTPException(413, "Image is too large even after shrinking")
    return out.getvalue()


async def read_image(request: Request, side: int = 1280,
                     quality: int = 80) -> tuple[bytes, str]:
    if int(request.headers.get("content-length") or 0) > MAX_UPLOAD + 1_000_000:
        raise HTTPException(413, "Image must be under 10 MB")
    body = bytearray()
    if request.headers.get("content-type", "").startswith("multipart/"):
        form = await request.form()
        upload = next((v for v in form.values() if hasattr(v, "read")), None)
        if upload is None:
            raise HTTPException(400, "No image in the request")
        body = bytearray(await upload.read())
    else:
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_UPLOAD:
                raise HTTPException(413, "Image must be under 10 MB")
    if len(body) > MAX_UPLOAD:
        raise HTTPException(413, "Image must be under 10 MB")
    is_jpeg = body[:3] == b"\xff\xd8\xff"
    is_png = body[:8] == b"\x89PNG\r\n\x1a\n"
    is_webp = body[:4] == b"RIFF" and body[8:12] == b"WEBP"
    if not (is_jpeg or is_png or is_webp):
        raise HTTPException(415, "Only JPG, PNG or WEBP")
    return await run_in_threadpool(shrink, bytes(body), side, quality), "image/jpeg"


@router.post("/user-listings/{listing_id}/photos", status_code=201)
async def add_photo(listing_id: int, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    own(db, listing_id, user)
    if db.query(ListingPhoto).filter_by(listing_id=listing_id).count() >= MAX_PHOTOS:
        raise HTTPException(400, f"Maximum {MAX_PHOTOS} photos")
    data, kind = await read_image(request)
    photo = ListingPhoto(listing_id=listing_id, content_type=kind, data=data)
    db.add(photo)
    db.commit()
    return {"id": photo.id}


@router.post("/user-listings/{listing_id}/docs", status_code=201)
async def add_doc(listing_id: int, kind: Literal["identity", "property"], request: Request,
                  db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    own(db, listing_id, user)
    if db.query(ListingDoc).filter_by(listing_id=listing_id, kind=kind).count() >= 3:
        raise HTTPException(400, "Maximum 3 documents of each kind")
    data, ctype = await read_image(request, side=1600, quality=85)
    doc = ListingDoc(listing_id=listing_id, kind=kind, content_type=ctype, data=data)
    db.add(doc)
    db.commit()
    return {"id": doc.id}


@router.post("/user-listings/{listing_id}/publish")
def publish(listing_id: int, db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    row = own(db, listing_id, user)
    if db.query(ListingPhoto).filter_by(listing_id=listing_id).count() < 4:
        raise HTTPException(400, "Add at least 4 photos")
    if not db.query(ListingDoc).filter_by(listing_id=listing_id, kind="identity").count():
        raise HTTPException(400, "Add at least 1 identity proof")
    row.status, row.published_at = "active", utc_now()
    db.commit()
    return {"ok": True}


@router.get("/user-listings")
def feed(category: Optional[str] = None, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    q = (db.query(PropertyListing, Property)
         .join(Property, Property.id == PropertyListing.property_id)
         .filter(PropertyListing.status == "active"))
    if category:
        q = q.filter(Property.land_use_category == category)
    extras = {e.listing_id: e.data for e in db.query(ListingExtra)}
    return [{
        **extras.get(l.id, {}),
        "is_mine": l.owner_id == user.id,
        "id": l.id, "title": l.title, "purpose": l.purpose, "currency": l.currency,
        "price": float(l.asking_price)
        if extras.get(l.id, {}).get("show_price", True) or l.owner_id == user.id else None,
        "description": l.description,
        "category": p.land_use_category, "property_type": p.property_type,
        "area": p.area, "address": p.address,
        "docs": [i for (i,) in db.query(ListingDoc.id).filter_by(listing_id=l.id, kind="property")],
        "photos": [i for (i,) in db.query(ListingPhoto.id).filter_by(listing_id=l.id)],
    } for l, p in q.order_by(PropertyListing.id.desc()).limit(50)]


@router.get("/listing-photos/{photo_id}")
def photo(photo_id: int, db: Session = Depends(get_db)):
    row = db.get(ListingPhoto, photo_id)
    listing = db.get(PropertyListing, row.listing_id) if row else None
    if not listing or listing.status != "active":
        raise HTTPException(404, "Photo not found")
    return Response(row.data, media_type=row.content_type)


class InterestIn(BaseModel):
    message: str = Field(min_length=2, max_length=1000)


def active(db: Session, listing_id: int) -> PropertyListing:
    row = db.get(PropertyListing, listing_id)
    if not row or row.status != "active":
        raise HTTPException(404, "Listing not found")
    return row


@router.post("/user-listings/{listing_id}/interest", status_code=201)
def interest(listing_id: int, data: InterestIn, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """Add to cart and Message both land here, so the poster sees who is interested."""
    row = active(db, listing_id)
    db.add(PropertyEnquiry(
        listing_id=row.id, property_id=row.property_id, owner_id=row.owner_id,
        user_id=user.id, enquiry_type="info", message=data.message, status="new"))
    db.commit()
    return {"ok": True}


@router.get("/user-listings/{listing_id}/interests")
def interests(listing_id: int, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    own(db, listing_id, user)
    rows = (db.query(PropertyEnquiry, User).join(User, User.id == PropertyEnquiry.user_id)
            .filter(PropertyEnquiry.listing_id == listing_id)
            .order_by(PropertyEnquiry.id.desc()))
    return [{"name": u.name, "phone": u.phone, "message": e.message} for e, u in rows]


@router.get("/user-listings/{listing_id}/contact")
def contact(listing_id: int, db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    owner = db.get(User, active(db, listing_id).owner_id)
    return {"phone": owner.phone}


@router.get("/listing-docs/{doc_id}")
def document(doc_id: int, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    doc = db.get(ListingDoc, doc_id)
    row = db.get(PropertyListing, doc.listing_id) if doc else None
    if not row or (row.owner_id != user.id
                   and (doc.kind != "property" or row.status != "active")):
        raise HTTPException(404, "Document not found")
    return Response(doc.data, media_type=doc.content_type)


class BrokerIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=20)
    password: str = Field(min_length=8, max_length=72)


@router.post("/broker-signup", status_code=201)
def broker_signup(data: BrokerIn, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == data.email.lower()).first():
        raise HTTPException(400, "Email already registered")
    db.add(User(name=data.name.strip(), email=data.email.lower(), phone=data.phone,
                password_hash=hash_password(data.password), role=Role.broker))
    db.commit()
    return {"ok": True}
