"""Isolated test database and TestClient fixtures for backend integration tests."""

from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Lease, Property, PropertyStatus, Role, Unit, User
from app.security import create_token, hash_password


@pytest.fixture()
def db_session():
    """Create a fresh isolated in-memory SQLite database per test."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture()
def client(db_session):
    """FastAPI TestClient wired to the isolated test database session."""

    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def seeded_data(db_session):
    """Seed isolated test users, properties, units, and active leases."""
    tenant_a = User(
        name="Tenant A",
        email="tenanta@example.com",
        phone="1111111111",
        password_hash=hash_password("pass1234"),
        role=Role.tenant,
    )
    tenant_b = User(
        name="Tenant B",
        email="tenantb@example.com",
        phone="2222222222",
        password_hash=hash_password("pass1234"),
        role=Role.tenant,
    )
    owner_a = User(
        name="Owner A",
        email="ownera@example.com",
        phone="3333333333",
        password_hash=hash_password("pass1234"),
        role=Role.owner,
    )
    provider = User(
        name="Tech Pro",
        email="tech@example.com",
        phone="4444444444",
        password_hash=hash_password("pass1234"),
        role=Role.service_provider,
        service_type="plumber,electrician",
    )
    db_session.add_all([tenant_a, tenant_b, owner_a, provider])
    db_session.flush()

    prop_a = Property(
        title="Palm View Residence",
        property_type="apartment",
        area="Marina",
        address="101 Marina Walk",
        bedrooms=2,
        rent_amount=8000,
        status=PropertyStatus.rented,
        owner_id=owner_a.id,
    )
    prop_b = Property(
        title="Hilltop Villa",
        property_type="villa",
        area="Hills",
        address="22 Hilltop Rd",
        bedrooms=4,
        rent_amount=15000,
        status=PropertyStatus.rented,
    )
    db_session.add_all([prop_a, prop_b])
    db_session.flush()

    unit_a = Unit(property_id=prop_a.id, unit_number="A-101", floor=1)
    unit_b = Unit(property_id=prop_b.id, unit_number="B-202", floor=2)
    db_session.add_all([unit_a, unit_b])
    db_session.flush()

    lease_a = Lease(
        unit_id=unit_a.id,
        tenant_id=tenant_a.id,
        start_date=date.today() - timedelta(days=30),
        end_date=date.today() + timedelta(days=335),
        rent_amount=8000,
        is_active=True,
    )
    lease_b = Lease(
        unit_id=unit_b.id,
        tenant_id=tenant_b.id,
        start_date=date.today() - timedelta(days=30),
        end_date=date.today() + timedelta(days=335),
        rent_amount=15000,
        is_active=True,
    )
    db_session.add_all([lease_a, lease_b])
    db_session.commit()

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "owner_a": owner_a,
        "provider": provider,
        "prop_a": prop_a,
        "prop_b": prop_b,
        "unit_a": unit_a,
        "unit_b": unit_b,
        "tokens": {
            "tenant_a": create_token(tenant_a.id, tenant_a.role.value),
            "tenant_b": create_token(tenant_b.id, tenant_b.role.value),
            "owner_a": create_token(owner_a.id, owner_a.role.value),
            "provider": create_token(provider.id, provider.role.value),
        },
    }
