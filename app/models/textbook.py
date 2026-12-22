from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class Textbook(Base):
    """一条记录对应一次生成尝试。外部受理前也有稳定的本地 ID。"""

    __tablename__ = "textbooks"
    __table_args__ = (
        Index("ix_textbooks_owner_created", "user_id", "created_at", "id"),
        Index("ix_textbooks_poll", "next_poll"),
        {"comment": "用户教材生成记录，每次生成尝试独立保存，包含进度和下载信息"},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="教材记录 ID，提交前分配，用于防止同一次生成重复扣费")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), comment="所属用户 ID，关联 users.id，按登录账号隔离教材")
    session_id: Mapped[str] = mapped_column(String(128), comment="外部教材会话 ID，同一会话可有多次生成记录")
    job_id: Mapped[str | None] = mapped_column(String(128), unique=True, comment="外部生成任务 ID，唯一，尚未确认外部受理时为空")
    previous_job: Mapped[str | None] = mapped_column(String(128), comment="提交前该会话最近一次外部任务 ID，用于超时后辨别新旧任务")
    title: Mapped[str] = mapped_column(Text, comment="教材标题，外部标题尚未生成时使用需求主题")
    mode: Mapped[str | None] = mapped_column(String(20), comment="排版模式，html 为标准排版，image_pages 为整页彩图")
    status: Mapped[str] = mapped_column(String(16), comment="生成状态，pending 排队中，running 生成中，succeeded 已完成，failed 失败")
    progress: Mapped[int] = mapped_column(default=0, comment="生成进度百分比，取值 0 至 100")
    stage: Mapped[str] = mapped_column(Text, default="", comment="当前生成阶段的文字说明")
    pages: Mapped[int | None] = mapped_column(comment="实际生成的 PDF 页数，未知时为空")
    download_url: Mapped[str | None] = mapped_column(Text, comment="外部教材服务返回的 PDF 下载地址，转存至 S3 后清空")
    object_key: Mapped[str | None] = mapped_column(Text, comment="教材 PDF 在私有 S3 桶中的对象键，转存成功后写入")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="任务创建时间，历史导入使用外部任务原始创建时间")
    next_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="下次允许查询外部进度的时间，任务结束后为空")


class Listening(Base):
    """ticket 是本站记录 ID，查询、判分都必须再核对登录账号。"""
    __tablename__ = "listenings"
    __table_args__ = (
        Index("ix_listenings_owner_created", "user_id", "created_at", "id"),
        {"comment": "用户听力生成任务，记录生成进度、音频存储位置和判分材料"},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="本站听力任务 ID，前端用作查询和交卷凭据 ticket")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), comment="所属用户 ID，查询和判分时校验账号归属")
    job_id: Mapped[str] = mapped_column(String(128), unique=True, comment="外部听力任务唯一编号，用于查询生成进度")
    status: Mapped[str] = mapped_column(String(16), default="pending", comment="任务状态，pending 排队中，running 处理中，succeeded 已完成，failed 生成失败")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        comment="听力任务本地创建时间（UTC），迁移前记录统一使用迁移时间",
    )
    next_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, comment="下次允许轮询或重试转存的时间，任务结束后为空")
    object_key: Mapped[str | None] = mapped_column(Text, comment="听力 MP3 在私有 S3 桶中的对象键，转存成功后写入")
    material: Mapped[dict] = mapped_column(JSON, default=dict, comment="处理中保存进度和阶段，完成后保存标题、题目、答案、解析、原文及逐句时间信息")
