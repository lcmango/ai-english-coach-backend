from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import get_settings


def database_url():
    # 接受现有 .env 中的 PostgreSQL 连接串，统一使用项目安装的 psycopg 驱动。
    value = get_settings().database_url
    if not value:
        raise RuntimeError("DATABASE_URL is required")
    url = make_url(value.get_secret_value())
    if url.get_backend_name() not in {"postgres", "postgresql"}:
        raise RuntimeError("DATABASE_URL must point to PostgreSQL")
    return url.set(drivername="postgresql+psycopg")


@lru_cache
def get_engine():
    return create_engine(database_url(), pool_pre_ping=True, hide_parameters=True)


def get_db():
    with Session(get_engine(), expire_on_commit=False) as db:
        yield db
