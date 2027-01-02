from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.database import Base, engine
from app import models, pro_models, owner_manager_models, transaction_models  # noqa: F401  (register tables)
from app.routers import (
    auth,
    broker_automation,
    broker_followups,
    broker_viewings,
    discovery,
    marketplace,
    owner_marketplace_automation,
    phase7_8_broker,
    phase7_8_owner,
    phase8_buyer,
    phase8_manager,
    properties,
    portal_auth,
    owner_portal,
    manager_portal,
    passport_reports,
    photo_ai,
    push,
)

def is_auto_schema_creation_enabled() -> bool:
    """Return True strictly when explicitly opted in via AUTO_CREATE_TABLES=true."""
    return bool(settings.AUTO_CREATE_TABLES)


if is_auto_schema_creation_enabled():
    Base.metadata.create_all(bind=engine)

app = FastAPI(title="Propverse Services API", version="2.1")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(properties.router)
app.include_router(discovery.router)
app.include_router(discovery.ai_search_router)
if settings.ENABLE_AI_ROUTER:
    # Legacy operations/services routers depend on `tier_workflow_service` -> external AI repo
    from app.routers import ai, operations, services

    app.include_router(operations.router)
    app.include_router(services.router)
    app.include_router(ai.router)
app.include_router(portal_auth.router)
app.include_router(owner_portal.router)
app.include_router(manager_portal.router)
app.include_router(marketplace.router)
app.include_router(broker_automation.router)
app.include_router(broker_viewings.router)
app.include_router(broker_followups.router)
app.include_router(owner_marketplace_automation.router)
app.include_router(phase7_8_owner.router)
app.include_router(phase7_8_broker.router)
app.include_router(phase8_buyer.router)
app.include_router(phase8_manager.router)
app.include_router(passport_reports.router)
app.include_router(photo_ai.router)
app.include_router(push.router)
from app.routers import market, user_listings
app.include_router(user_listings.router)
app.include_router(market.router)
push.start()


@app.get("/")
def health():
    return {"status": "Propverse Services backend running"}
