"""清理已由 users 取代的两张空表。"""

from alembic import op

revision = "0004_drop_empty_legacy_tables"
down_revision = "0003_simplify_users"
branch_labels = None
depends_on = None


def upgrade():
    # 锁定两张表后再检查，避免检查与删除之间有旧进程写入。
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE password_credentials, user_contacts IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM password_credentials)
                OR EXISTS (SELECT 1 FROM user_contacts) THEN
                RAISE EXCEPTION 'Legacy tables are not empty';
            END IF;
        END $$;
    """)
    op.drop_table("user_contacts")
    op.drop_table("password_credentials")


def downgrade():
    # 创建原结构。该迁移只允许删除空表，因此没有旧数据需要恢复。
    import sqlalchemy as sa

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
