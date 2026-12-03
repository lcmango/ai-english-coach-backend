from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """所有业务模型共用一份元数据，供 Alembic 检测表结构。"""
