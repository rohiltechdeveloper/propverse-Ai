from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DB_URL: str
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    TOKEN_EXPIRE_MINUTES: int = 480
    CORS_ORIGINS: str = (
        "http://localhost:3000,http://localhost:5173,http://localhost:5174,http://localhost:5175,http://localhost:8080,"
        "http://127.0.0.1:3000,http://127.0.0.1:5173,http://127.0.0.1:5174,http://127.0.0.1:5175,http://127.0.0.1:8080"
    )
    EMERGENCY_ALERT_ENABLED: bool = True
    EMERGENCY_ALERT_EMAIL: str | None = None
    EMERGENCY_ALERT_PHONE: str | None = None
    EMERGENCY_ALERT_RECIPIENT: str | None = None
    OFFER_TTL_MINUTES: int = 60
    ENABLE_AI_ROUTER: bool = True
    AUTO_CREATE_TABLES: bool = False
    PROPVERSE_AI_PATH: str | None = None
    AI_ENGINE_BASE_URL: str = "http://127.0.0.1:8001"
    AI_ENGINE_API_KEY: str | None = None
    AI_ENGINE_CONNECT_TIMEOUT_SECONDS: float = 5.0
    AI_ENGINE_REQUEST_TIMEOUT_SECONDS: float = 30.0
    AI_ENGINE_MAX_RETRIES: int = 2
    BROKER_WORKER_POLL_SECONDS: float = 2.0
    BROKER_WORKER_LEASE_SECONDS: int = 120
    BROKER_WORKER_MAX_ATTEMPTS: int = 5
    BROKER_WORKER_BASE_BACKOFF_SECONDS: int = 15
    BROKER_WORKER_MAX_BACKOFF_SECONDS: int = 900
    VIEWING_DEFAULT_DURATION_MINUTES: int = 30
    VIEWING_BOOKING_BUFFER_MINUTES: int = 15
    VIEWING_BUSINESS_START_HOUR: int = 9
    VIEWING_BUSINESS_END_HOUR: int = 19
    VIEWING_REMINDER_24H_ENABLED: bool = True
    VIEWING_REMINDER_2H_ENABLED: bool = True
    FOLLOWUP_NEW_ENQUIRY_DELAY_MINUTES: int = 30
    FOLLOWUP_QUALIFIED_LEAD_DELAY_HOURS: int = 24
    FOLLOWUP_CLIENT_RESPONSE_DELAY_HOURS: int = 48
    FOLLOWUP_SCAN_INTERVAL_SECONDS: int = 60
    FOLLOWUP_REMINDER_ENABLED: bool = True
    CALENDAR_PROVIDER: str = "internal"
    CALENDAR_INTEGRATION_ENABLED: bool = False
    NOTIFICATION_PROVIDER: str = "in_app"

    # External Notification Providers (Email SMTP, Twilio SMS, WhatsApp)
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_FROM_EMAIL: str | None = None
    SMTP_USE_TLS: bool = True
    SMTP_USE_SSL: bool = False

    TWILIO_ACCOUNT_SID: str | None = None
    TWILIO_AUTH_TOKEN: str | None = None
    TWILIO_FROM_PHONE: str | None = None
    TWILIO_WHATSAPP_FROM: str | None = None

    WHATSAPP_CLOUD_ACCESS_TOKEN: str | None = None
    WHATSAPP_CLOUD_PHONE_NUMBER_ID: str | None = None

    # External Calendar Provider (Google Calendar v3)
    GOOGLE_CALENDAR_ID: str = "primary"
    GOOGLE_CALENDAR_ACCESS_TOKEN: str | None = None
    GOOGLE_CALENDAR_REFRESH_TOKEN: str | None = None
    GOOGLE_CALENDAR_CLIENT_ID: str | None = None
    GOOGLE_CALENDAR_CLIENT_SECRET: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origins_list(self) -> list[str]:
        origins = [item.strip() for item in self.CORS_ORIGINS.split(",") if item.strip()]
        return origins or ["http://localhost:3000"]


settings = Settings()
