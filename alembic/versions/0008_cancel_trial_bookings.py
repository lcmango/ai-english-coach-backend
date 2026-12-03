"""保留试听取消记录，并允许重新预约已释放的时段。"""

import sqlalchemy as sa
from alembic import op

revision = "0008_cancel_trial_bookings"
down_revision = "0007_create_trial_bookings"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "trial_bookings",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), comment="取消时间，未取消时为空"),
    )
    op.alter_column("trial_bookings", "slot_id", comment="关联的试听时段 ID", existing_type=sa.Uuid())
    op.create_table_comment("trial_bookings", "试听预约记录及学员报名时的学习需求")
    op.create_index(
        "uq_trial_bookings_active_slot", "trial_bookings", ["slot_id"],
        unique=True, postgresql_where=sa.text("cancelled_at IS NULL"),
    )
    op.drop_constraint("uq_trial_bookings_slot", "trial_bookings", type_="unique")


def downgrade():
    # 时段有多条历史记录时，恢复旧约束会失败，以免迁移静默删除预约历史。
    op.create_unique_constraint("uq_trial_bookings_slot", "trial_bookings", ["slot_id"])
    op.drop_index("uq_trial_bookings_active_slot", table_name="trial_bookings")
    op.alter_column("trial_bookings", "slot_id", comment="已占用的试听时段 ID", existing_type=sa.Uuid())
    op.create_table_comment("trial_bookings", "已确认的试听预约及学员报名时的学习需求")
    op.drop_column("trial_bookings", "cancelled_at")
