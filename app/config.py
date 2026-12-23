from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # 本地从项目根目录读取 .env，部署时环境变量优先。
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Popcorn API"
    tutor_agreement_version: str = "v1"
    tutor_submission_interval_seconds: int = Field(60, ge=1)
    tutor_submission_daily_limit: int = Field(5, ge=1)
    database_url: SecretStr | None = None
    auth_code_secret: SecretStr | None = None
    textbook_api_base_url: str = ""
    textbook_api_key: SecretStr | None = None
    aws_region: str = ""
    aws_s3_bucket: str = ""
    aws_access_key_id: SecretStr | None = None
    aws_secret_access_key: SecretStr | None = None
    pay_key: SecretStr | None = None
    pay_notify_secret: SecretStr | None = None
    auth_dev_mode: bool = False
    auth_cookie_secure: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
