"""Application settings, read from environment variables (or a .env file)."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = Field(
        default="postgresql+psycopg://civicmind:civicmind@localhost:5432/civicmind",
        description="SQLAlchemy URL for PostgreSQL with PostGIS.",
    )
    jwt_secret: str = Field(..., description="Secret for signing access tokens. At least 32 characters.")
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    min_password_length: int = 10
    road_moratorium_months: int = Field(
        default=12, description="A relaid road should not be cut again for this many months."
    )

    @field_validator("jwt_secret")
    @classmethod
    def _secret_strength(cls, value: str) -> str:
        if len(value) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters long")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
