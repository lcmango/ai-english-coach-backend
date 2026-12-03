"""为学员增加密码凭据、联系方式和密码接口限流。"""

from alembic import op
import sqlalchemy as sa

revision = "0002_password_and_contact"
down_revision = "0001_student_auth"
branch_labels = None
depends_on = None


def upgrade():
    # 追加新表，既有手机号身份、验证码和会话数据继续使用。
    op.create_table(
        "password_credentials",
        sa.Column("username", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
    )
    op.create_table(
        "user_contacts",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.String(254), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "password_rate_limits",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
    )


def downgrade():
    for table in ("password_rate_limits", "user_contacts", "password_credentials"):
        op.drop_table(table)
