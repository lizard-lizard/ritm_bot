"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for Solo-CRM bot."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str = Field(default="", alias="BOT_TOKEN")
    db_path: str = Field(default="data/crm.db", alias="DB_PATH")
    admin_ids_raw: str = Field(default="", alias="ADMIN_IDS")
    admin_api_secret: str = Field(default="", alias="ADMIN_API_SECRET")

    pro_price_stars: int = Field(default=150, alias="PRO_PRICE_STARS")
    pro_price_rub: int = Field(default=299, alias="PRO_PRICE_RUB")
    pro_duration_days: int = Field(default=30, alias="PRO_DURATION_DAYS")
    trial_days: int = Field(default=14, alias="TRIAL_DAYS")

    payment_provider_token: str = Field(default="", alias="PAYMENT_PROVIDER_TOKEN")
    promo_codes_raw: str = Field(default="STARTPRO:30,DEMO7:7", alias="PROMO_CODES")
    reminder_poll_seconds: int = Field(default=60, alias="REMINDER_POLL_SECONDS")

    # Telegram Mini App (Web App) server settings
    webapp_url: str = Field(default="", alias="WEBAPP_URL")
    railway_public_domain: str = Field(default="", alias="RAILWAY_PUBLIC_DOMAIN")
    webapp_host: str = Field(default="0.0.0.0", alias="WEBAPP_HOST")
    webapp_port: int = Field(default=8080, validation_alias=AliasChoices("WEBAPP_PORT", "PORT"))
    demo_mode: bool = Field(default=False, alias="DEMO_MODE")

    @model_validator(mode="after")
    def _normalize_webapp_url(self) -> Settings:
        url = self.webapp_url.strip()
        if not url and self.railway_public_domain.strip():
            url = self.railway_public_domain.strip()
        if url:
            url = url.rstrip("/")
            if not url.startswith(("http://", "https://")):
                url = f"https://{url}"
            elif url.startswith("http://") and not url.startswith(("http://localhost", "http://127.0.0.1")):
                url = "https://" + url[len("http://"):]
        self.webapp_url = url
        return self

    @field_validator(
        "pro_price_stars",
        "pro_price_rub",
        "pro_duration_days",
        "trial_days",
        "reminder_poll_seconds",
        "webapp_port",
    )
    @classmethod
    def _positive_int(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("Configuration numeric value must be positive")
        return v

    @property
    def admin_ids(self) -> set[int]:
        """Parse comma-separated Telegram admin user IDs."""
        result: set[int] = set()
        for part in self.admin_ids_raw.split(","):
            part = part.strip()
            if part and part.lstrip("-").isdigit():
                result.add(int(part))
        return result

    @property
    def promo_codes(self) -> dict[str, int]:
        """Parse PROMO_CODES like 'STARTPRO:30,DEMO7:7' into uppercase code -> days."""
        codes: dict[str, int] = {}
        for item in self.promo_codes_raw.split(","):
            item = item.strip()
            if ":" not in item:
                continue
            code, days_str = item.split(":", 1)
            code = code.strip().upper()
            days_str = days_str.strip()
            if code and days_str.isdigit() and int(days_str) > 0:
                codes[code] = int(days_str)
        return codes


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
