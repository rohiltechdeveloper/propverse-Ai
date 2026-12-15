from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.database import Base, engine
from app import models, pro_models  # noqa: F401  (register tables)
from app.routers import auth, properties, operations, services

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Propverse Services API", version="2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],      # in production, allow only your app URL
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(properties.router)
app.include_router(operations.router)
app.include_router(services.router)


@app.get("/")
def health():
    return {"status": "Propverse Services backend running"}