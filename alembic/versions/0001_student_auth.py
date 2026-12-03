"""创建学员账号、登录身份、验证码和登录会话。"""

from alembic import op
import sqlalchemy as sa

revision = "0001_student_auth"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # 身份和会话引用同一个学员 UUID，删除学员时由数据库级联处理。
    op.create_table("users",
                    sa.Column("id", sa.Uuid(), primary_key=True),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("login_identities",
                    sa.Column("id", sa.Uuid(), primary_key=True),
                    sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("kind", sa.String(16), nullable=False),
                    sa.Column("identifier", sa.String(254), nullable=False),
                    sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
                    sa.UniqueConstraint("kind", "identifier", name="uq_login_identity"))
    op.create_index("ix_login_identities_user_id", "login_identities", ["user_id"])
    op.create_table("verification_codes",
                    sa.Column("id", sa.Uuid(), primary_key=True),
                    sa.Column("phone", sa.String(16), nullable=False),
                    sa.Column("source", sa.String(45), nullable=False),
                    sa.Column("digest", sa.String(64), nullable=False),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("consumed_at", sa.DateTime(timezone=True)),
                    sa.Column("attempts", sa.Integer(), nullable=False))
    op.create_index("ix_code_phone_created", "verification_codes", ["phone", "created_at"])
    op.create_index("ix_code_source_created", "verification_codes", ["source", "created_at"])
    op.create_table("login_sessions",
                    sa.Column("digest", sa.String(64), primary_key=True),
                    sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_login_sessions_user_id", "login_sessions", ["user_id"])
    op.create_index("ix_login_sessions_expires_at", "login_sessions", ["expires_at"])


def downgrade():
    for table in ("login_sessions", "verification_codes", "login_identities", "users"):
        op.drop_table(table)
