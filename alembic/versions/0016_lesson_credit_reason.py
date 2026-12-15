"""保存运营后台发放课时的原因，保留已有流水。"""

import sqlalchemy as sa
from alembic import op

revision = "0016_lesson_credit_reason"
down_revision = "0015_comment_admin_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "lesson_credit_events",
        sa.Column("reason", sa.String(500), nullable=True, comment="后台发放原因；历史流水和预约相关流水可为空"),
    )


def downgrade() -> None:
    op.drop_column("lesson_credit_events", "reason")
