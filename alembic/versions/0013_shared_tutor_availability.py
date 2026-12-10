"""将老师开放时间统一到现有半小时网格，保留两类预约的时段记录。"""

from alembic import op
import sqlalchemy as sa

revision = "0013_shared_tutor_availability"
down_revision = "0012_comment_lesson_tables"
branch_labels = None
depends_on = None

TRIAL_COMMENT = "老师的真实试听排期，每个时段容纳一位学员"
LESSON_COMMENT = "老师开放的正式课时段，每个时段最多接受一笔有效预约"
GRID_COMMENTS = (
    ("id", "试听时段 ID", "共享开放时间格 ID"),
    ("starts_at", "试听开始时间", "半小时开放格开始时间"),
    ("is_open", "是否开放接受新预约", "是否开放供试听和正式课使用"),
)


def upgrade():
    # 导入旧正式课的未来开放时间。已有格子代表老师明确设置过的状态和链接，保留原值。
    op.execute("""
        INSERT INTO trial_slots (id, tutor_id, starts_at, is_open)
        SELECT gen_random_uuid(), tutor_id, lesson_slots.starts_at + cell.shift, true
        FROM lesson_slots
        CROSS JOIN (VALUES (interval '0 minutes'), (interval '30 minutes')) AS cell(shift)
        WHERE lesson_slots.is_open AND lesson_slots.starts_at > CURRENT_TIMESTAMP
          AND mod(extract(epoch FROM lesson_slots.starts_at), 1800) = 0
          AND lesson_slots.ends_at = lesson_slots.starts_at + interval '50 minutes'
        ON CONFLICT (tutor_id, starts_at) DO NOTHING
    """)
    # 共享网格可先开放再配置链接；保留原正式课记录和所有预约外键。
    op.alter_column("lesson_slots", "meeting_url", existing_type=sa.String(2048), nullable=True)
    op.create_table_comment("trial_slots", "老师的共享半小时开放网格，供试听和正式课预约",
                            existing_comment=TRIAL_COMMENT)
    for column, old, new in GRID_COMMENTS:
        op.alter_column("trial_slots", column, comment=new, existing_comment=old)
    op.create_table_comment("lesson_slots", "正式课预约使用的时段和上课链接，开放时间由老师共享排期管理",
                            existing_comment=LESSON_COMMENT)
    op.alter_column("lesson_slots", "is_open", comment="迁移前的正式课开放状态，供历史兼容",
                    existing_comment="是否开放接受新预约")


def downgrade():
    # 网格已可能被老师修改或被试听预约引用，回退时保留网格和预约。
    # 旧表要求非空链接，无链接的记录用空字符串表示。
    op.execute("UPDATE lesson_slots SET meeting_url = '' WHERE meeting_url IS NULL")
    op.alter_column("lesson_slots", "meeting_url", existing_type=sa.String(2048), nullable=False)
    op.create_table_comment("trial_slots", TRIAL_COMMENT)
    for column, old, new in GRID_COMMENTS:
        op.alter_column("trial_slots", column, comment=old, existing_comment=new)
    op.create_table_comment("lesson_slots", LESSON_COMMENT)
    op.alter_column("lesson_slots", "is_open", comment="是否开放接受新预约")
