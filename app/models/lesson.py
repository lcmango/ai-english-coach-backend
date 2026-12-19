from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class LessonCredit(Base):
    __tablename__ = "lesson_credits"
    __table_args__ = (
        CheckConstraint("available >= 0 AND frozen >= 0 AND consumed >= 0", name="ck_lesson_credit_nonnegative"),
        {"comment": "学员正式课课时账户，记录可用、冻结和已消耗课时"},
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True, comment="学员账号 ID")
    available: Mapped[int] = mapped_column(server_default="0", comment="可用于新预约的课时数")
    frozen: Mapped[int] = mapped_column(server_default="0", comment="已预约待结算的课时数")
    consumed: Mapped[int] = mapped_column(server_default="0", comment="完课或确认爽约后已扣除的课时数")


class LessonSlot(Base):
    __tablename__ = "lesson_slots"
    __table_args__ = (
        UniqueConstraint("tutor_id", "starts_at", name="uq_lesson_slot_start"),
        CheckConstraint("ends_at > starts_at", name="ck_lesson_slot_range"),
        {"comment": "正式课预约使用的时段和上课链接，开放时间由老师共享排期管理"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4, comment="正式课时段 ID")
    tutor_id: Mapped[UUID] = mapped_column(ForeignKey("tutors.id"), comment="授课老师 ID")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="正式课开始时间")
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="正式课结束时间，首版为开始后 50 分钟")
    meeting_url: Mapped[str | None] = mapped_column(String(2048), comment="上课链接，仅向拥有已确认预约的学员返回")
    is_open: Mapped[bool] = mapped_column(server_default=text("true"), comment="迁移前的正式课开放状态，供历史兼容")


class LessonBooking(Base):
    __tablename__ = "lesson_bookings"
    __table_args__ = (
        UniqueConstraint("user_id", "request_key", name="uq_lesson_booking_request"),
        CheckConstraint(
            "status IN ('confirmed', 'cancelled', 'completed', 'student_no_show')",
            name="ck_lesson_booking_status",
        ),
        {"comment": "学员正式课预约记录，保留取消、完课和爽约结果"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4, comment="正式课预约 ID")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("lesson_credits.user_id"), comment="预约学员的课时账户 ID")
    slot_id: Mapped[UUID] = mapped_column(ForeignKey("lesson_slots.id"), comment="关联的正式课时段 ID")
    payment_no: Mapped[str | None] = mapped_column(ForeignKey("purchased_credits.number"), comment="冻结的原支付单，通用赠课为空")
    request_key: Mapped[UUID] = mapped_column(comment="创建预约的幂等键，同一学员内唯一")
    status: Mapped[str] = mapped_column(String(20), server_default="confirmed", comment="预约状态，confirmed 已确认、cancelled 已取消、completed 已完成、student_no_show 学员爽约")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="预约创建时间")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="取消或课后结算时间")
    resolved_by: Mapped[str | None] = mapped_column(String(128), comment="执行取消或结算的学员 ID 或后台操作者标识")
    resolution: Mapped[str | None] = mapped_column(String(20), comment="终态动作，student_cancelled 学员取消、tutor_cancelled 老师取消、completed 完课、student_no_show 学员爽约")


class LessonCreditEvent(Base):
    __tablename__ = "lesson_credit_events"
    __table_args__ = (
        UniqueConstraint("booking_id", "phase", name="uq_lesson_credit_event_phase"),
        CheckConstraint(
            "(phase IN ('grant', 'refund', 'restore') AND booking_id IS NULL AND reference IS NOT NULL) OR "
            "(phase IN ('freeze', 'settle') AND booking_id IS NOT NULL AND reference IS NULL)",
            name="ck_lesson_credit_event_source",
        ),
        {"comment": "正式课课时流水，记录发放、冻结和结算导致的余额变动"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4, comment="课时流水 ID")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("lesson_credits.user_id"), comment="发生余额变动的学员账号 ID")
    booking_id: Mapped[UUID | None] = mapped_column(ForeignKey("lesson_bookings.id"), comment="关联的正式课预约 ID，发放时为空")
    reference: Mapped[str | None] = mapped_column(String(128), unique=True, comment="全局唯一的课时发放单号，预约相关流水为空")
    phase: Mapped[str] = mapped_column(String(10), comment="流水阶段，grant 发放、freeze 冻结、settle 结算")
    actor: Mapped[str] = mapped_column(String(128), comment="触发课时变动的学员 ID 或后台操作者标识")
    reason: Mapped[str | None] = mapped_column(String(500), comment="后台发放原因；历史流水和预约相关流水可为空")
    available_delta: Mapped[int] = mapped_column(comment="可用课时变动量")
    frozen_delta: Mapped[int] = mapped_column(comment="冻结课时变动量")
    consumed_delta: Mapped[int] = mapped_column(comment="已消耗课时变动量")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="课时流水记录时间")


class TutorLessonOccupancy(Base):
    __tablename__ = "tutor_lesson_occupancy"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ck_tutor_occupancy_range"),
        CheckConstraint(
            "(trial_booking_id IS NULL) <> (lesson_booking_id IS NULL)", name="ck_tutor_occupancy_source",
        ),
        # 半开区间允许前一节的结束时间等于后一节的开始时间。
        ExcludeConstraint(
            ("tutor_id", "="), (func.tstzrange(text("starts_at"), text("ends_at"), "[)"), "&&"),
            name="excl_tutor_occupancy_overlap", using="gist",
        ),
        Index("ix_tutor_occupancy_tutor_start", "tutor_id", "starts_at"),
        {"comment": "试听与正式课共用的老师排期占用，防止同一老师的预约时间重叠"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4, comment="排期占用记录 ID")
    tutor_id: Mapped[UUID] = mapped_column(ForeignKey("tutors.id"), comment="被占用排期的老师 ID")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="占用开始时间，包含该时刻")
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="占用结束时间，不包含该时刻")
    trial_booking_id: Mapped[UUID | None] = mapped_column(ForeignKey("trial_bookings.id", ondelete="CASCADE"), unique=True, comment="来源试听预约 ID，与正式课预约 ID 二选一")
    lesson_booking_id: Mapped[UUID | None] = mapped_column(ForeignKey("lesson_bookings.id"), unique=True, comment="来源正式课预约 ID，与试听预约 ID 二选一")
