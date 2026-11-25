from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Application
    app_name: str = "HRMS Self Service"
    app_env: str = "development"
    debug: bool = False

    # Zoho OAuth
    zoho_client_id: str
    zoho_client_secret: str
    zoho_redirect_uri: str
    zoho_accounts_url: str = "https://accounts.zoho.in"

    # Zoho People
    zoho_api_domain: str = "https://www.zohoapis.in"
    zoho_refresh_token: str

    # Organization
    org_timezone: str = "UTC"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

@lru_cache
def get_settings() -> Settings:
    return Settings()
