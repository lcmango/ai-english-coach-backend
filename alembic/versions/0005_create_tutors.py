"""创建老师档案表。"""

import sqlalchemy as sa
from alembic import op

revision = "0005_create_tutors"
down_revision = "0004_drop_empty_legacy_tables"
branch_labels = None
depends_on = None


def upgrade():
    # 新老师先保存为草稿，审核资料后再公开。
    op.create_table(
        "tutors",
        sa.Column("id", sa.Uuid(), primary_key=True, comment="老师 ID，供排期和预约引用"),
        sa.Column("name", sa.String(100), nullable=False, comment="前端展示的老师姓名"),
        sa.Column("avatar_url", sa.Text(), comment="头像地址，未配置时由前端展示默认头像"),
        sa.Column("bio", sa.Text(), comment="面向学员的老师简介"),
        sa.Column(
            "specialties", sa.ARRAY(sa.String(50)), nullable=False,
            server_default=sa.text("'{}'"), comment="擅长方向的标签编码，显示文案由前端翻译",
        ),
        sa.Column(
            "is_published", sa.Boolean(), nullable=False,
            server_default=sa.false(), comment="是否公开展示，新档案默认不上架",
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(), comment="档案创建时间",
        ),
        comment="老师公开档案，供老师列表和试听选老师使用",
    )


def downgrade():
    op.drop_table("tutors")
