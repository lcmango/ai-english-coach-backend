"""保留旧教材下载地址，后台逐步转存。听力答案仅供服务端判分。"""
import sqlalchemy as sa
from alembic import op

revision = "0018_material_storage"
down_revision = "0017_textbooks"


def upgrade():
    op.add_column("textbooks", sa.Column("object_key", sa.Text()))
    op.create_table(
        "listenings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", sa.String(128), unique=True, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("next_poll", sa.DateTime(timezone=True), index=True),
        sa.Column("object_key", sa.Text()),
        sa.Column("material", sa.JSON(), nullable=False),
    )
    op.execute("UPDATE textbooks SET next_poll = now() WHERE status = 'succeeded' AND download_url IS NOT NULL")


def downgrade():
    op.drop_table("listenings")
    op.drop_column("textbooks", "object_key")
