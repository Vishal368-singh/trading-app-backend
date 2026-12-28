"""Application settings loaded from environment variables and the project .env file."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "Trading App API"
    APP_ENV: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"
    SERVER_HOST: str = "0.0.0.0"
    PORT: int = 8000
    # Optional public API origin for image links behind a reverse proxy.
    # When blank, API responses use the host of the current request.
    PUBLIC_BASE_URL: str = ""
    CORS_ALLOW_ORIGINS: str = "http://localhost:4200,https://ticar.in"

    DATABASE_URL: str
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT_SECONDS: int = 30
    DB_POOL_RECYCLE_SECONDS: int = 1800
    DB_POOL_PRE_PING: bool = True

    REDIS_URL: str = "redis://localhost:6379/0"

    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    MARKET_DATA_PROVIDER: str = "mock"
    SUBSCRIPTIONS_ENFORCED: bool = True
    # development_auto activates checkout immediately. Set to provider only
    # after a payment provider and its verified webhook have been configured.
    SUBSCRIPTION_PAYMENT_MODE: str = "development_auto"
    SUBSCRIPTION_PAYMENT_PROVIDER: str = ""
    SUBSCRIPTION_PAYMENT_WEBHOOK_SECRET: str = ""
    INSTRUMENT_MASTER_TIMEOUT_SECONDS: float = 60.0
    INSTRUMENT_MASTER_URL: str = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
    INSTRUMENT_MASTER_BATCH_SIZE: int = 1000

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
