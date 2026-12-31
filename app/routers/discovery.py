"""Standalone Property Discovery Agent 1 routers (Buy/Rent tab-aware).

Zero dependencies on maintenance, triage, emergency, notification, manager-assignment,
approval-history, or repair-verification modules.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_ai import PropertyDiscoverySearchIn, PropertyDiscoverySearchOut
from app.services.ai_discovery_service import (
    DiscoveryRateLimitError,
    DiscoveryServiceError,
    DiscoveryValidationError,
    enforce_discovery_rate_limit,
    search_properties_with_ai,
)

router = APIRouter(prefix="/api/v1/discovery", tags=["Property Discovery"])
ai_search_router = APIRouter(prefix="/api/ai", tags=["Property Discovery"])


def _run_property_discovery_search(
    data: PropertyDiscoverySearchIn,
    db: Session,
    user: User,
) -> PropertyDiscoverySearchOut:
    try:
        enforce_discovery_rate_limit(user.id)
        return search_properties_with_ai(db, data)
    except DiscoveryRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except DiscoveryValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DiscoveryServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/search",
    response_model=PropertyDiscoverySearchOut,
    summary="User Panel Buy/Rent AI property discovery search",
    responses={
        401: {"description": "Authentication required."},
        422: {"description": "Invalid search input or active tab."},
        429: {"description": "Discovery rate limit exceeded."},
        503: {"description": "Discovery service temporarily unavailable."},
    },
)
def v1_property_discovery_search(
    data: PropertyDiscoverySearchIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """User Panel v1 endpoint for Buy/Rent natural-language property search."""
    return _run_property_discovery_search(data, db, user)


@ai_search_router.post(
    "/property-search",
    response_model=PropertyDiscoverySearchOut,
    summary="Natural-language Dubai property search (Buy / Rent tab-aware)",
    responses={
        401: {"description": "Authentication required."},
        422: {"description": "Invalid search input or active tab."},
        429: {"description": "Discovery rate limit exceeded."},
        503: {"description": "Discovery service temporarily unavailable."},
    },
)
def ai_property_search(
    data: PropertyDiscoverySearchIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Search published available properties matching extracted natural-language criteria."""
    return _run_property_discovery_search(data, db, user)
