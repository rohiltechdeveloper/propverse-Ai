"""Creates a test job.  Use:  python add_test_job.py plumber"""
import secrets
import sys

from app.constants import SERVICE_TYPES
from app.database import SessionLocal
from app.models import MaintenanceRequest, Role, User
from app.security import hash_password

service = sys.argv[1] if len(sys.argv) > 1 else "plumber"
if service not in SERVICE_TYPES:
    raise SystemExit(f"Use one of: {', '.join(SERVICE_TYPES)}")

with SessionLocal() as db:
    customer = db.query(User).filter_by(email="testcustomer@example.com").first()
    if not customer:
        customer = User(name="Test Customer", email="testcustomer@example.com",
                        phone="0000000000", role=Role.tenant,
                        password_hash=hash_password(secrets.token_urlsafe(16)))
        db.add(customer)
        db.flush()
    db.add(MaintenanceRequest(
        raised_by=customer.id, service_type=service,
        title=f"Test {SERVICE_TYPES[service]} job",
        description="Testing only", address="Test address"))
    db.commit()
print(f"Test {service} job added")
