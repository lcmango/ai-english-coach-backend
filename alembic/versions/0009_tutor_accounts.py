"""绑定老师登录账号，并补充学员显示名。"""

import sqlalchemy as sa
from alembic import op

revision = "0009_tutor_accounts"
down_revision = "0008_cancel_trial_bookings"
branch_labels = None
depends_on = None


def upgrade():
    # 可空字段兼容现有档案和学员，老师账号由运营显式绑定。
    op.add_column("users", sa.Column("display_name", sa.String(100), comment="学员显示名，供授课老师查看"))
    op.add_column("tutors", sa.Column("user_id", sa.Uuid(), comment="运营绑定的登录账号 ID，未绑定时为空"))
    op.create_foreign_key("fk_tutors_user_id", "tutors", "users", ["user_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint("uq_tutors_user_id", "tutors", ["user_id"])
    op.alter_column(
        "trial_slots", "meeting_url", existing_type=sa.String(2048),
        comment="上课链接，向未取消预约的学员及授课老师返回",
    )


def downgrade():
    op.alter_column(
        "trial_slots", "meeting_url", existing_type=sa.String(2048),
        comment="上课链接，仅向该时段的预约学员返回",
    )
    op.drop_constraint("uq_tutors_user_id", "tutors", type_="unique")
    op.drop_constraint("fk_tutors_user_id", "tutors", type_="foreignkey")
    op.drop_column("tutors", "user_id")
    op.drop_column("users", "display_name")
