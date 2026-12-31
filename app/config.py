from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DB_URL: str
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    TOKEN_EXPIRE_MINUTES: int = 480
    CORS_ORIGINS: str = (
        "http://localhost:3000,http://localhost:5173,http://localhost:5174,http://localhost:8080,"
        "http://127.0.0.1:3000,http://127.0.0.1:5173,http://127.0.0.1:5174,http://127.0.0.1:8080"
    )
    EMERGENCY_ALERT_ENABLED: bool = True
    EMERGENCY_ALERT_EMAIL: str | None = None
    EMERGENCY_ALERT_PHONE: str | None = None
    EMERGENCY_ALERT_RECIPIENT: str | None = None
    OFFER_TTL_MINUTES: int = 60
    ENABLE_AI_ROUTER: bool = True
    AUTO_CREATE_TABLES: bool = False
    PROPVERSE_AI_PATH: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origins_list(self) -> list[str]:
        origins = [item.strip() for item in self.CORS_ORIGINS.split(",") if item.strip()]
        return origins or ["http://localhost:3000"]


settings = Settings()
