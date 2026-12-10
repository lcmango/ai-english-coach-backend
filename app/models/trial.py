from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class TrialSlot(Base):
    __tablename__ = "trial_slots"
    __table_args__ = (
        UniqueConstraint("tutor_id", "starts_at", name="uq_trial_slots_tutor_start"),
        # 试听为 25 分钟。统一在 UTC 整点或半点开始，同一老师的时段就不会重叠。
        CheckConstraint("mod(extract(epoch from starts_at), 1800) = 0", name="ck_trial_slots_start_grid"),
        {"comment": "老师的共享半小时开放网格，供试听和正式课预约"},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="共享开放时间格 ID")
    tutor_id: Mapped[UUID] = mapped_column(ForeignKey("tutors.id"), comment="授课老师 ID")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="半小时开放格开始时间")
    is_open: Mapped[bool] = mapped_column(server_default=true(), comment="是否开放供试听和正式课使用")
    meeting_url: Mapped[str | None] = mapped_column(String(2048), comment="上课链接，向未取消预约的学员及授课老师返回")


class TrialBooking(Base):
    __tablename__ = "trial_bookings"
    __table_args__ = (
        # 取消记录保留，同一时段只允许一条未取消的预约。
        Index("uq_trial_bookings_active_slot", "slot_id", unique=True, postgresql_where=text("cancelled_at IS NULL")),
        CheckConstraint("audience IN ('child', 'adult')", name="ck_trial_bookings_audience"),
        CheckConstraint("level BETWEEN 0 AND 2", name="ck_trial_bookings_level"),
        CheckConstraint("goal BETWEEN 0 AND 5", name="ck_trial_bookings_goal"),
        Index("ix_trial_bookings_user_created", "user_id", "created_at"),
        {"comment": "试听预约记录及学员报名时的学习需求"},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="试听预约 ID")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), comment="预约学员 ID")
    slot_id: Mapped[UUID] = mapped_column(ForeignKey("trial_slots.id"), comment="关联的试听时段 ID")
    audience: Mapped[str] = mapped_column(String(5), comment="学习对象，child 为少儿，adult 为成人")
    level: Mapped[int] = mapped_column(comment="英语基础，0 为入门，1 为基础交流，2 为进阶")
    goal: Mapped[int] = mapped_column(comment="学习目标，依次为口语、发音、听力、职场、旅行、面试")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="预约确认时间",
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="取消时间，未取消时为空")
