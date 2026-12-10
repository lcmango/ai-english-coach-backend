"""补充正式课业务表及迁移版本表的中文注释。"""

from alembic import op

revision = "0012_comment_lesson_tables"
down_revision = "0011_formal_lessons"
branch_labels = None
depends_on = None

COMMENTS = [('lesson_credits',
  ('学员正式课课时账户，记录可用、冻结和已消耗课时',
   {'user_id': '学员账号 ID',
    'available': '可用于新预约的课时数',
    'frozen': '已预约待结算的课时数',
    'consumed': '完课或确认爽约后已扣除的课时数'})),
 ('lesson_slots',
  ('老师开放的正式课时段，每个时段最多接受一笔有效预约',
   {'id': '正式课时段 ID',
    'tutor_id': '授课老师 ID',
    'starts_at': '正式课开始时间',
    'ends_at': '正式课结束时间，首版为开始后 50 分钟',
    'meeting_url': '上课链接，仅向拥有已确认预约的学员返回',
    'is_open': '是否开放接受新预约'})),
 ('lesson_bookings',
  ('学员正式课预约记录，保留取消、完课和爽约结果',
   {'id': '正式课预约 ID',
    'user_id': '预约学员的课时账户 ID',
    'slot_id': '关联的正式课时段 ID',
    'request_key': '创建预约的幂等键，同一学员内唯一',
    'status': '预约状态，confirmed 已确认、cancelled 已取消、completed 已完成、student_no_show 学员爽约',
    'created_at': '预约创建时间',
    'resolved_at': '取消或课后结算时间',
    'resolved_by': '执行取消或结算的学员 ID 或后台操作者标识',
    'resolution': '终态动作，student_cancelled 学员取消、tutor_cancelled 老师取消、completed 完课、student_no_show '
                  '学员爽约'})),
 ('lesson_credit_events',
  ('正式课课时流水，记录发放、冻结和结算导致的余额变动',
   {'id': '课时流水 ID',
    'user_id': '发生余额变动的学员账号 ID',
    'booking_id': '关联的正式课预约 ID，发放时为空',
    'reference': '全局唯一的课时发放单号，预约相关流水为空',
    'phase': '流水阶段，grant 发放、freeze 冻结、settle 结算',
    'actor': '触发课时变动的学员 ID 或后台操作者标识',
    'available_delta': '可用课时变动量',
    'frozen_delta': '冻结课时变动量',
    'consumed_delta': '已消耗课时变动量',
    'created_at': '课时流水记录时间'})),
 ('tutor_lesson_occupancy',
  ('试听与正式课共用的老师排期占用，防止同一老师的预约时间重叠',
   {'id': '排期占用记录 ID',
    'tutor_id': '被占用排期的老师 ID',
    'starts_at': '占用开始时间，包含该时刻',
    'ends_at': '占用结束时间，不包含该时刻',
    'trial_booking_id': '来源试听预约 ID，与正式课预约 ID 二选一',
    'lesson_booking_id': '来源正式课预约 ID，与试听预约 ID 二选一'})),
 ('alembic_version', ('Alembic 当前已应用的数据库迁移版本', {'version_num': '当前迁移版本标识'}))]


def upgrade():
    for table, (table_comment, columns) in COMMENTS:
        op.create_table_comment(table, table_comment)
        for column, comment in columns.items():
            op.alter_column(table, column, comment=comment)


def downgrade():
    for table, (table_comment, columns) in reversed(COMMENTS):
        for column, comment in columns.items():
            op.alter_column(table, column, comment=None, existing_comment=comment)
        op.drop_table_comment(table, existing_comment=table_comment)
