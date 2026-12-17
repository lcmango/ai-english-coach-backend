"""按账号保存教材生成任务和轮询进度。"""

import sqlalchemy as sa
from alembic import op

revision = "0017_textbooks"
down_revision = "0016_lesson_credit_reason"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "textbooks",
        sa.Column("id", sa.Uuid(), primary_key=True, comment="教材记录 ID，提交前分配，用于防止同一次生成重复扣费"),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, comment="所属用户 ID，关联 users.id，按登录账号隔离教材"),
        sa.Column("session_id", sa.String(128), nullable=False, comment="外部教材会话 ID，同一会话可有多次生成记录"),
        sa.Column("job_id", sa.String(128), unique=True, comment="外部生成任务 ID，唯一，尚未确认外部受理时为空"),
        sa.Column("previous_job", sa.String(128), comment="提交前该会话最近一次外部任务 ID，用于超时后辨别新旧任务"),
        sa.Column("title", sa.Text(), nullable=False, comment="教材标题，外部标题尚未生成时使用需求主题"),
        sa.Column("mode", sa.String(20), comment="排版模式，html 为标准排版，image_pages 为整页彩图"),
        sa.Column("status", sa.String(16), nullable=False, comment="生成状态，pending 排队中，running 生成中，succeeded 已完成，failed 失败"),
        sa.Column("progress", sa.Integer(), nullable=False, comment="生成进度百分比，取值 0 至 100"),
        sa.Column("stage", sa.Text(), nullable=False, comment="当前生成阶段的文字说明"),
        sa.Column("pages", sa.Integer(), comment="实际生成的 PDF 页数，未知时为空"),
        sa.Column("download_url", sa.Text(), comment="生成成功后的 PDF 下载地址，仅向所属账号返回"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, comment="任务创建时间，历史导入使用外部任务原始创建时间"),
        sa.Column("next_poll", sa.DateTime(timezone=True), comment="下次允许查询外部进度的时间，任务结束后为空"),
        comment="用户教材生成记录，每次生成尝试独立保存，包含进度和下载信息",
    )
    # 账号列表使用创建时间和主键稳定分页，后台按到期时间领取轮询任务。
    op.create_index("ix_textbooks_owner_created", "textbooks", ["user_id", "created_at", "id"])
    op.create_index("ix_textbooks_poll", "textbooks", ["next_poll"])


def downgrade() -> None:
    op.drop_table("textbooks")
