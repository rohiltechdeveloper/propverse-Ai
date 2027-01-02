"""Arrival time, payment link, manager accounts and listing verification. No new tables."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import MaintenanceRequest, Role, User
from app.owner_manager_models import Notification, PropertyListing
from app.pro_models import JobExtra
from app.routers.user_listings import ListingDoc, ListingExtra
from app.security import hash_password

router = APIRouter(prefix="/api/extras", tags=["Extras"])


def notify(db: Session, user_id: int, title: str, message: str, booking_id=None):
    db.add(Notification(user_id=user_id, title=title, message=message, type="info",
                        booking_id=booking_id))


def job_of(db: Session, mid: int, user: User) -> MaintenanceRequest:
    job = db.get(MaintenanceRequest, mid)
    if not job or user.id not in (job.raised_by, job.assigned_to):
        raise HTTPException(404, "Booking not found")
    return job


def save_extra(db: Session, mid: int, **values):
    row = db.get(JobExtra, mid, with_for_update=True)
    if not row:
        row = JobExtra(booking_id=mid, data={})
        db.add(row)
    row.data = {**(row.data or {}), **values}


@router.get("/jobs/{mid}")
def job_info(mid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    job = job_of(db, mid, user)
    row = db.get(JobExtra, mid)
    data = (row.data or {}) if row else {}
    return {"status": job.status, "eta": data.get("eta"), "price": data.get("price"),
            "payment_url": data.get("payment_url"),
            "payment_status": data.get("payment_status")}


class EtaIn(BaseModel):
    minutes: int = Field(ge=5, le=1440)


@router.post("/jobs/{mid}/eta")
def set_eta(mid: int, data: EtaIn, db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    job = job_of(db, mid, user)
    if job.assigned_to != user.id or job.status != "assigned":
        raise HTTPException(400, "Accept the job first")
    eta = (datetime.now(timezone.utc) + timedelta(minutes=data.minutes)).isoformat()
    save_extra(db, mid, eta=eta)
    notify(db, job.raised_by, "Technician is coming",
           f"{user.name} will arrive in about {data.minutes} minutes", mid)
    db.commit()
    return {"ok": True}


class PayLinkIn(BaseModel):
    amount: float = Field(gt=0, lt=1_000_000)
    url: str = Field(max_length=500, pattern=r"^https://\S+$")


@router.post("/jobs/{mid}/payment-link")
def payment_link(mid: int, data: PayLinkIn, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    job = job_of(db, mid, user)
    if job.assigned_to != user.id or job.status != "completed":
        raise HTTPException(400, "Complete the job first")
    row = db.get(JobExtra, mid)
    if row and (row.data or {}).get("payment_status") == "paid":
        raise HTTPException(400, "This job is already paid")
    save_extra(db, mid, price=data.amount, payment_url=data.url, payment_status="unpaid")
    notify(db, job.raised_by, "Payment link",
           f"Pay AED {data.amount:.2f} for {job.title}", mid)
    db.commit()
    return {"ok": True}


class ManagerIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=20)
    password: str = Field(min_length=8, max_length=72)


@router.post("/managers", status_code=201)
def create_manager(data: ManagerIn, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    if user.role not in (Role.broker, Role.owner, Role.super_admin, Role.admin):
        raise HTTPException(403, "Only an owner or broker can create a manager")
    email = data.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(400, "Email already registered")
    db.add(User(name=data.name.strip(), email=email, phone=data.phone,
                password_hash=hash_password(data.password), role=Role.manager))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------ admin verification

def admin(user: User = Depends(get_current_user)) -> User:
    if user.role not in (Role.super_admin, Role.admin):
        raise HTTPException(403, "Admins only")
    return user


@router.get("/admin/listings")
def admin_listings(db: Session = Depends(get_db), user: User = Depends(admin)):
    docs = {}
    for doc_id, listing_id, kind in db.query(ListingDoc.id, ListingDoc.listing_id, ListingDoc.kind):
        docs.setdefault(listing_id, []).append({"id": doc_id, "kind": kind})
    rows = (db.query(PropertyListing).filter(PropertyListing.id.in_(docs or [0]))
            .order_by(PropertyListing.id.desc()).limit(200))
    out = []
    for row in rows:
        extra = db.get(ListingExtra, row.id)
        owner = db.get(User, row.owner_id)
        out.append({"id": row.id, "title": row.title, "status": row.status,
                    "owner": owner.name if owner else "",
                    "verification": (extra.data or {}).get("verification", "pending")
                    if extra else "pending",
                    "docs": docs[row.id]})
    return out


@router.get("/admin/docs/{doc_id}")
def admin_doc(doc_id: int, db: Session = Depends(get_db), user: User = Depends(admin)):
    doc = db.get(ListingDoc, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return Response(doc.data, media_type=doc.content_type,
                    headers={"Cache-Control": "no-store"})


class VerifyIn(BaseModel):
    approve: bool


@router.post("/admin/listings/{listing_id}/verify")
def verify(listing_id: int, data: VerifyIn, db: Session = Depends(get_db),
           user: User = Depends(admin)):
    row = db.get(PropertyListing, listing_id)
    if not row:
        raise HTTPException(404, "Listing not found")
    extra = db.get(ListingExtra, listing_id)
    if not extra:
        extra = ListingExtra(listing_id=listing_id, data={})
        db.add(extra)
    extra.data = {**(extra.data or {}),
                  "verification": "approved" if data.approve else "rejected"}
    if not data.approve:
        row.status = "rejected"      # hidden from buyers and tenants
    elif row.status == "rejected":
        row.status = "active"
    notify(db, row.owner_id, "Documents " + ("approved" if data.approve else "rejected"),
           row.title)
    db.commit()
    return {"ok": True}


PAGE = """<!doctype html><meta charset="utf-8"><title>Verify listings</title>
<style>body{font-family:system-ui;max-width:760px;margin:24px auto;padding:0 12px}
input,button{padding:8px 12px;margin:4px}div.c{border:1px solid #ccc;border-radius:12px;padding:12px;margin:10px 0}
img{max-width:100%;margin-top:8px}</style>
<h2>Document verification</h2>
<form id="f"><input id="e" type="email" placeholder="Admin email">
<input id="p" type="password" placeholder="Password"><button>Login</button></form><div id="list"></div>
<script>
let token;
const api=async(u,body)=>{const r=await fetch(u,{method:body?'POST':'GET',body:body&&JSON.stringify(body),
 headers:{'Content-Type':'application/json',...(token&&{Authorization:'Bearer '+token})}});
 if(!r.ok)throw new Error((await r.json()).detail||r.status);return r};
const el=(t,text)=>{const x=document.createElement(t);if(text)x.textContent=text;return x};
const run=f=>f().catch(e=>alert(e.message));
async function load(){const rows=await(await api('/api/extras/admin/listings')).json();
 list.replaceChildren(...rows.map(l=>{const c=el('div');c.className='c';
  c.append(el('b',l.title),el('p',l.owner+' | '+l.status+' | '+l.verification));
  for(const d of l.docs){const b=el('button','View '+d.kind+' #'+d.id);b.onclick=()=>run(async()=>{
    const img=el('img');img.src=URL.createObjectURL(await(await api('/api/extras/admin/docs/'+d.id)).blob());c.append(img)});c.append(b)}
  for(const [t,ok] of [['Approve',true],['Reject',false]]){const b=el('button',t);b.onclick=()=>run(async()=>{
    await api('/api/extras/admin/listings/'+l.id+'/verify',{approve:ok});await load()});c.append(b)}
  return c}))}
f.onsubmit=ev=>{ev.preventDefault();run(async()=>{
 token=(await(await api('/api/auth/login',{email:e.value,password:p.value})).json()).access_token;f.remove();await load()})};
</script>"""


@router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page():
    return PAGE
