# PROPVERSE AI — Property Owner & Manager Backend Setup (MySQL Workbench)

This document explains the new `/api/v1` Owner & Manager backend modules and MySQL 8.0 database tables added inside `propverse-ai-backend` **without breaking any existing `/api` mobile, auth, or AI endpoints**.

## 1. Set Up Your Database in MySQL Workbench

Choose the script that matches your MySQL Workbench schema:

- **Brand-new empty database/schema:** Run [`migrations/001_full_schema_mysql.sql`](migrations/001_full_schema_mysql.sql) after `USE <your_database_name>;`. It creates all base tables plus all 19 Owner & Manager portal tables (`InnoDB`, `utf8mb4`).
- **Existing `propverse_ai` database (already has `users`, `properties`, `units`, `maintenance_requests`):** Run [`migrations/002_owner_manager_upgrade_mysql.sql`](migrations/002_owner_manager_upgrade_mysql.sql). It adds only the 19 new portal tables and safely backfills initial `manager_assignments` rows without altering or dropping existing data.

## 2. Configure `.env` (Never Commit Secrets)

Point your local `.env` inside `propverse-ai-backend/propverse-ai-backend/propverse-ai-backend/` to your MySQL Workbench database and frontends:

```env
DB_URL=mysql+pymysql://<user>:<password>@localhost:3306/<your_database_name>
SECRET_KEY=<your-strong-secret-key>
CORS_ORIGINS=http://localhost:5173,http://localhost:5174,http://127.0.0.1:5173,http://127.0.0.1:5174
PROPVERSE_AI_PATH=<absolute-path-to-Propverse-AI-engine-repo>
```

## 3. Python 3.11+ Virtual Environment

The copied `venv/` inside this folder points to another developer's machine (`C:\Users\Vishvapriya\...`). Create a fresh Python 3.11+ environment locally:

```powershell
py -3.11 -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
```

## 4. Optional Demo Seed Data (Dev Only)

```powershell
$env:DEMO_SEED_PASSWORD = "<choose-a-local-dev-password>"
python scripts/seed_owner_manager_demo.py
```

Seeded accounts (all created with zero rental/payment records):
- Owners: `tariq.almansoori@propverse-demo.ae`, `huda.alrostamani@propverse-demo.ae`
- Managers: `alex.morgan@propverse-demo.ae` (multi-owner!), `omar.nassar@propverse-demo.ae`
- Tenants: `nadia.ahmed@propverse-demo.ae`, `faisal.k@propverse-demo.ae`
- Technicians: `imran.elec@propverse-demo.ae`, `ravi.plumb@propverse-demo.ae`

## 5. Run Server & Verify Tests

```powershell
uvicorn app.main:app --reload --port 8000
pytest tests/test_owner_manager_portal.py -v
```

Open Swagger UI at `http://localhost:8000/docs` to inspect:
- **Portal Auth** (`/api/v1/auth/*`)
- **Owner Portal & Properties** (`/api/v1/owner/*`, `/api/v1/properties/*`, `/api/v1/manager-assignments*`)
- **Manager Operations, Repairs & Approvals** (`/api/v1/manager/*`, `/api/v1/complaints*`, `/api/v1/repairs*`, `/api/v1/approvals*`)
- **Property Passport, Notifications & Reports** (`/api/v1/properties/{id}/passport`, `.../assets`, `.../maintenance-history`, `.../inspections`, `.../documents`, `/api/v1/notifications*`, `/api/v1/reports/*`)

## 6. Key Files Added

| File | Purpose |
| :--- | :--- |
| `app/owner_manager_models.py` | 19 additive SQLAlchemy 2.0 tables (no rental/accounting fields) |
| `app/owner_manager_deps.py` | Canonical role mapping, JWT `jti` revocation, strict `manager_assignments` scoping, notifications, read-only AI snapshot reader |
| `app/schemas_portal.py` | Pydantic v2 request/validation schemas |
| `app/routers/portal_auth.py` | `/api/v1/auth` login, profile, password change, logout, owner threshold |
| `app/routers/owner_portal.py` | Owner dashboard, properties/units, manager invite/assign/reassign/end/history |
| `app/routers/manager_portal.py` | Manager dashboard, units/occupancies/tenants/technicians, complaints/notes/safety lock, repairs/verify/rework, approvals/events |
| `app/routers/passport_reports.py` | Property Passport, assets, append-only history, inspections, documents, notifications & non-financial reports |
| `migrations/001_full_schema_mysql.sql` | Full MySQL 8.0 bootstrap script for an empty MySQL Workbench schema |
| `migrations/002_owner_manager_upgrade_mysql.sql` | Additive MySQL 8.0 upgrade script for an existing `propverse_ai` schema |
| `scripts/seed_owner_manager_demo.py` | Idempotent dev seed script |
| `tests/test_owner_manager_portal.py` | End-to-end RBAC, isolation, history, verification, approval & report tests |
