# FastAPI + MySQL (SQLAlchemy)
# Assumed: users(id, name, role, service, area, is_available)
#          bookings(id, provider_id, status, rating)
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from database import get_db  # unga project path ku maathunga

router = APIRouter(prefix="/providers", tags=["providers"])
# Login venum na: APIRouter(..., dependencies=[Depends(get_current_user)])

SQL = text("""
SELECT u.id, u.name, u.area, u.is_available,
       ROUND(COALESCE(AVG(b.rating), 0), 1) AS rating,
       COALESCE(SUM(b.status = 'completed'), 0) AS completed,
       COALESCE(SUM(b.status IN ('accepted', 'in_progress')), 0) AS active
FROM users u
LEFT JOIN bookings b ON b.provider_id = u.id
WHERE u.role = 'provider' AND u.service = :service
GROUP BY u.id, u.name, u.area, u.is_available
ORDER BY u.is_available DESC,    -- offline last
         (active > 0) ASC,        -- free before busy
         (u.area = :area) DESC,
         rating DESC,
         completed DESC
""")


@router.get("/recommended")
def recommended(service: str, area: str = "", db: Session = Depends(get_db)):
    rows = db.execute(SQL, {"service": service, "area": area}).mappings().all()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "area": r["area"],
            "status": "offline" if not r["is_available"]
            else "busy" if r["active"] else "available",
            "rating": float(r["rating"]),
            "completed": int(r["completed"]),
        }
        for r in rows
    ]