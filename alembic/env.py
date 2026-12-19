from alembic import context
from sqlalchemy import create_engine, pool

from app.database import database_url
from app.models import Base, auth, lesson, payment, textbook, trial, tutor  # noqa: F401  导入模型以注册表结构。

# 迁移与 API 共用连接配置；仅显式执行 alembic 命令时才修改数据库。
if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url(), poolclass=pool.NullPool, hide_parameters=True)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
