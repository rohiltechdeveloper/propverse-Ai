# Propverse backend - services module (customer + technician)

1. Unzip this folder anywhere.
2. In PowerShell (venv active):
       python install_services.py D:\PROJECTS\propverse-ai-backend
3. uvicorn restarts by itself (--reload). Open http://localhost:8000/docs -> "services" section.

What the installer does: copies app/service_models.py + app/routers/services.py into your project,
and patches app/main.py (backup: main.py.bak) to import the tables before create_all and mount the
router at /api/services/...  (same prefix as your auth router).
