"""Use only with test data: ALL DATA will be deleted."""
from sqlalchemy import text
from app.database import Base, engine
from app import models  # noqa: F401  (register tables)

db_name = engine.url.database
if input(f"ALL data in '{db_name}' will be deleted. Type YES: ") != "YES":
    raise SystemExit("Cancelled")

with engine.begin() as conn:
    conn.execute(text(f"DROP DATABASE `{db_name}`"))
    conn.execute(text(f"CREATE DATABASE `{db_name}` "
                      "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))

engine.dispose()
Base.metadata.create_all(bind=engine)
print("Database reset done")
