"""创建试听时段和预约表。"""

import sqlalchemy as sa
from alembic import op

revision = "0007_create_trial_bookings"
down_revision = "0006_comment_auth_tables"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "trial_slots",
        sa.Column("id", sa.Uuid(), primary_key=True, comment="试听时段 ID"),
        sa.Column("tutor_id", sa.Uuid(), sa.ForeignKey("tutors.id"), nullable=False, comment="授课老师 ID"),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False, comment="试听开始时间"),
        sa.Column("is_open", sa.Boolean(), nullable=False, server_default=sa.true(), comment="是否开放接受新预约"),
        sa.Column("meeting_url", sa.String(2048), comment="上课链接，仅向该时段的预约学员返回"),
        sa.UniqueConstraint("tutor_id", "starts_at", name="uq_trial_slots_tutor_start"),
        sa.CheckConstraint("mod(extract(epoch from starts_at), 1800) = 0", name="ck_trial_slots_start_grid"),
        comment="老师的真实试听排期，每个时段容纳一位学员",
    )
    op.create_table(
        "trial_bookings",
        sa.Column("id", sa.Uuid(), primary_key=True, comment="试听预约 ID"),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False, comment="预约学员 ID"),
        sa.Column("slot_id", sa.Uuid(), sa.ForeignKey("trial_slots.id"), nullable=False, comment="已占用的试听时段 ID"),
        sa.Column("audience", sa.String(5), nullable=False, comment="学习对象，child 为少儿，adult 为成人"),
        sa.Column("level", sa.Integer(), nullable=False, comment="英语基础，0 为入门，1 为基础交流，2 为进阶"),
        sa.Column("goal", sa.Integer(), nullable=False, comment="学习目标，依次为口语、发音、听力、职场、旅行、面试"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(), comment="预约确认时间",
        ),
        sa.UniqueConstraint("slot_id", name="uq_trial_bookings_slot"),
        sa.CheckConstraint("audience IN ('child', 'adult')", name="ck_trial_bookings_audience"),
        sa.CheckConstraint("level BETWEEN 0 AND 2", name="ck_trial_bookings_level"),
        sa.CheckConstraint("goal BETWEEN 0 AND 5", name="ck_trial_bookings_goal"),
        comment="已确认的试听预约及学员报名时的学习需求",
    )
    op.create_index("ix_trial_bookings_user_created", "trial_bookings", ["user_id", "created_at"])


def downgrade():
    op.drop_table("trial_bookings")
    op.drop_table("trial_slots")
