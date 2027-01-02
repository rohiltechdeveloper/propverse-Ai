"""Property marketplace (owner / broker post, browse, cart, call, message, sold).

New tables only (pv_*). Existing tables are not changed; in-app notifications are
added to the existing `notifications` table.
"""
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary,
                        String, Text, select)
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.database import Base, get_db
from app.deps import get_current_user
from app.models import User
from app.owner_manager_models import Notification

log = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/api/market", tags=["market"])

TYPES = ["House", "Studio", "Commercial", "Shop", "Hospital", "School", "College", "Empty land"]
DEALS = ["sell", "rent", "lease"]
DOC_KINDS = ["ec", "legal", "history"]     # buyers can see these
PRIVATE_KINDS = ["proof", "licence"]       # only the person who uploaded
MAX_FILE = 4 * 1024 * 1024


class PvListing(Base):
    __tablename__ = "pv_listings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))          # owner | broker
    deal: Mapped[str] = mapped_column(String(10))          # sell | rent | lease
    ptype: Mapped[str] = mapped_column(String(20))
    area: Mapped[str] = mapped_column(String(100))
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    sqft: Mapped[int] = mapped_column(Integer)
    price: Mapped[int] = mapped_column(Integer)
    negotiable: Mapped[bool] = mapped_column(Boolean, default=False)
    show_price: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft|live|closed
    buyer_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class PvFile(Base):
    __tablename__ = "pv_files"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("pv_listings.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    content_type: Mapped[str] = mapped_column(String(30))
    data: Mapped[bytes] = mapped_column(LargeBinary(length=MAX_FILE + 1))


class PvCart(Base):
    __tablename__ = "pv_cart"
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("pv_listings.id"), primary_key=True)


class PvMessage(Base):
    __tablename__ = "pv_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("pv_listings.id"), index=True)
    buyer_id: Mapped[int] = mapped_column(Integer, index=True)
    sender_id: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ListingIn(BaseModel):
    role: str
    deal: str
    ptype: str
    area: str = Field(min_length=2, max_length=100)
    lat: float | None = None
    lng: float | None = None
    sqft: int = Field(gt=0, le=10_000_000)
    price: int = Field(gt=0, le=2_000_000_000)
    negotiable: bool = False
    show_price: bool = True
    details: dict = {}


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    buyer_id: int | None = None


class CloseIn(BaseModel):
    buyer_id: int


def _notify(db: Session, user_id: int, title: str, message: str):
    try:
        db.add(Notification(user_id=user_id, title=title, message=message, type="info"))
        db.commit()
    except Exception as e:  # the main action is already saved
        db.rollback()
        log.warning("Market notification failed: %s", e)


def _get(db: Session, lid: int, user: User) -> PvListing:
    row = db.get(PvListing, lid)
    if not row or (row.status == "draft" and row.user_id != user.id):
        raise HTTPException(404, "Property not found")
    return row


def _own(db: Session, lid: int, user: User) -> PvListing:
    row = _get(db, lid, user)
    if row.user_id != user.id:
        raise HTTPException(403, "Only the person who posted can do this")
    return row


def _files(db: Session, lid: int):
    return db.execute(select(PvFile.id, PvFile.kind).where(PvFile.listing_id == lid)
                      .order_by(PvFile.id)).all()


def _out(db: Session, row: PvListing, user: User) -> dict:
    mine = row.user_id == user.id
    seller = db.get(User, row.user_id)
    files = _files(db, row.id)
    return {
        "id": row.id, "mine": mine, "role": row.role, "deal": row.deal, "ptype": row.ptype,
        "area": row.area, "lat": row.lat, "lng": row.lng, "sqft": row.sqft,
        "price": row.price if (row.show_price or mine) else None,
        "negotiable": row.negotiable, "status": row.status, "details": row.details or {},
        "seller_name": seller.name if seller else "",
        "photos": [f.id for f in files if f.kind == "photo"],
        "docs": [{"id": f.id, "kind": f.kind} for f in files
                 if f.kind in DOC_KINDS or (mine and f.kind in PRIVATE_KINDS)],
        "in_cart": db.get(PvCart, (user.id, row.id)) is not None,
    }


@router.post("/listings")
def create(body: ListingIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if body.role not in ("owner", "broker") or body.deal not in DEALS or body.ptype not in TYPES:
        raise HTTPException(422, "Wrong role, deal or property type")
    row = PvListing(user_id=user.id, status="draft", **body.model_dump())
    db.add(row)
    db.commit()
    return {"id": row.id}


@router.post("/listings/{lid}/files/{kind}")
def upload(lid: int, kind: str, file: UploadFile = File(...), db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    _own(db, lid, user)
    if kind not in ["photo", *DOC_KINDS, *PRIVATE_KINDS]:
        raise HTTPException(422, "Unknown file kind")
    data = file.file.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise HTTPException(413, "Each image must be under 4 MB")
    if data[:3] == b"\xff\xd8\xff":
        ctype = "image/jpeg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        ctype = "image/png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ctype = "image/webp"
    else:
        raise HTTPException(415, "Upload a JPG, PNG or WEBP image")
    if len(_files(db, lid)) >= 20:
        raise HTTPException(409, "Too many files")
    db.add(PvFile(listing_id=lid, kind=kind, content_type=ctype, data=data))
    db.commit()
    return {"ok": True}


@router.post("/listings/{lid}/publish")
def publish(lid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _own(db, lid, user)
    kinds = [f.kind for f in _files(db, lid)]
    if kinds.count("photo") < 4:
        raise HTTPException(422, "Add at least 4 photos")
    if kinds.count("proof") < 2:
        raise HTTPException(422, "Add at least 2 identity proofs")
    if row.role == "broker" and "licence" not in kinds:
        raise HTTPException(422, "Brokers must add the business licence")
    if not user.phone:
        raise HTTPException(422, "Your account has no phone number")
    row.status = "live"
    db.commit()
    return {"ok": True}


@router.get("/listings")
def browse(mine: bool = False, cart: bool = False, db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    q = select(PvListing).order_by(PvListing.id.desc())
    if mine:
        q = q.where(PvListing.user_id == user.id)
    elif cart:
        q = q.join(PvCart, PvCart.listing_id == PvListing.id).where(PvCart.buyer_id == user.id)
    else:
        q = q.where(PvListing.status == "live")
    return [_out(db, r, user) for r in db.scalars(q.limit(100)).all()]


@router.get("/listings/{lid}")
def one(lid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _out(db, _get(db, lid, user), user)


@router.get("/photos/{fid}")
def photo(fid: int, db: Session = Depends(get_db)):
    f = db.get(PvFile, fid)
    if not f or f.kind != "photo":
        raise HTTPException(404, "Photo not found")
    return Response(f.data, media_type=f.content_type)


@router.get("/docs/{fid}")
def document(fid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    f = db.get(PvFile, fid)
    if not f:
        raise HTTPException(404, "Document not found")
    row = _get(db, f.listing_id, user)
    if f.kind in PRIVATE_KINDS and row.user_id != user.id:
        raise HTTPException(403, "Private document")
    return Response(f.data, media_type=f.content_type)


@router.post("/listings/{lid}/cart")
def add_cart(lid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _get(db, lid, user)
    if row.user_id == user.id or row.status != "live":
        raise HTTPException(409, "This property cannot be added")
    if not db.get(PvCart, (user.id, lid)):
        db.add(PvCart(buyer_id=user.id, listing_id=lid))
        db.commit()
        _notify(db, row.user_id, "Property added to cart",
                f"{user.name} ({user.phone or user.email}) added your {row.ptype} in {row.area}")
    return {"ok": True}


@router.delete("/listings/{lid}/cart")
def remove_cart(lid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    item = db.get(PvCart, (user.id, lid))
    if item:
        db.delete(item)
        db.commit()
    return {"ok": True}


@router.post("/listings/{lid}/call")
def call(lid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _get(db, lid, user)
    seller = db.get(User, row.user_id)
    if row.status != "live" or not seller or not seller.phone:
        raise HTTPException(409, "Call is not available")
    _notify(db, row.user_id, "Call about your property",
            f"{user.name} ({user.phone or user.email}) is calling about {row.ptype} in {row.area}")
    return {"phone": seller.phone}


def _buyer_of(row: PvListing, user: User, buyer_id: int | None) -> int:
    if row.user_id != user.id:
        return user.id
    if not buyer_id:
        raise HTTPException(422, "Choose a buyer")
    return buyer_id


@router.get("/listings/{lid}/messages")
def messages(lid: int, buyer_id: int | None = None, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    row = _get(db, lid, user)
    rows = db.scalars(select(PvMessage).where(
        PvMessage.listing_id == lid,
        PvMessage.buyer_id == _buyer_of(row, user, buyer_id)).order_by(PvMessage.id)).all()
    return [{"mine": m.sender_id == user.id, "text": m.text} for m in rows]


@router.post("/listings/{lid}/messages")
def send(lid: int, body: TextIn, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    row = _get(db, lid, user)
    buyer = _buyer_of(row, user, body.buyer_id)
    if row.user_id == user.id and not db.scalar(select(PvMessage.id).where(
            PvMessage.listing_id == lid, PvMessage.buyer_id == buyer).limit(1)) \
            and not db.get(PvCart, (buyer, lid)):
        raise HTTPException(403, "This person has not contacted you")
    db.add(PvMessage(listing_id=lid, buyer_id=buyer, sender_id=user.id, text=body.text))
    db.commit()
    other = row.user_id if user.id == buyer else buyer
    _notify(db, other, f"Message from {user.name}", body.text[:150])
    return {"ok": True}


@router.get("/listings/{lid}/leads")
def leads(lid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _own(db, lid, user)
    ids = set(db.scalars(select(PvCart.buyer_id).where(PvCart.listing_id == lid)).all())
    ids |= set(db.scalars(select(PvMessage.buyer_id).where(PvMessage.listing_id == lid)).all())
    people = [db.get(User, i) for i in ids]
    return [{"id": p.id, "name": p.name, "phone": p.phone, "email": p.email}
            for p in people if p]


@router.post("/listings/{lid}/close")
def close(lid: int, body: CloseIn, db: Session = Depends(get_db),
          user: User = Depends(get_current_user)):
    row = _own(db, lid, user)
    if row.status != "live" or body.buyer_id not in {p["id"] for p in leads(lid, db, user)}:
        raise HTTPException(409, "Choose one of the interested people")
    row.status, row.buyer_id = "closed", body.buyer_id
    db.commit()
    _notify(db, body.buyer_id, "Property confirmed",
            f"Your {row.deal} of {row.ptype} in {row.area} is confirmed. "
            "Use Services for electrical, plumbing and maintenance.")
    return {"ok": True}
