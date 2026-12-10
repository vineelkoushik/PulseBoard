from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    REDIS_URL: str
    JWT_SECRET: str
    ENV: str = "development"
    CORS_ORIGINS: str = "http://localhost:5173"

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )

    @model_validator(mode="after")
    def validate_security_settings(self):
        self.ENV = self.ENV.strip().lower()
        self.JWT_SECRET = self.JWT_SECRET.strip()

        if len(self.JWT_SECRET) < 32:
            raise ValueError(
                "JWT_SECRET must contain at least 32 characters"
            )

        if self.ENV not in {"development", "production"}:
            raise ValueError(
                "ENV must be development or production"
            )

        if self.ENV == "production":
            unsafe_secrets = {
                "replace-this-with-a-random-secret",
                "your-secret-key",
                "your_jwt_secret",
                "changeme",
                "secret",
            }

            if self.JWT_SECRET.lower() in unsafe_secrets:
                raise ValueError(
                    "Default JWT secrets are not allowed in production"
                )

        return self


settings = Settings()