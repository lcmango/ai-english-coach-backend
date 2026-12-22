"""为听力历史补充本地创建时间和按账号分页的索引。"""
import sqlalchemy as sa
from alembic import op

revision = "0023_listening_history"
down_revision = "0022_tutor_pricing"


def upgrade():
    # next_poll 会随轮询更新，无法还原创建时间。PostgreSQL 的 now() 在同一事务内固定，
    # 因此旧记录统一回填迁移事务开始时间；保留默认值，后续新建和旧 ticket 导入都自动记时。
    op.add_column("listenings", sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(),
        comment="听力任务本地创建时间（UTC），迁移前记录统一使用迁移时间",
    ))
    op.create_index("ix_listenings_owner_created", "listenings", ["user_id", "created_at", "id"])


def downgrade():
    op.drop_index("ix_listenings_owner_created", table_name="listenings")
    op.drop_column("listenings", "created_at")
