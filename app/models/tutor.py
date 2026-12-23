from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, CheckConstraint, DateTime, ForeignKey, Index, String, SmallInteger, Text, UniqueConstraint, Uuid, false, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class Tutor(Base):
    __tablename__ = "tutors"
    __table_args__ = (
        CheckConstraint(
            "unit_amount > 0 AND (NOT purchase_enabled OR unit_amount IS NOT NULL)", name="ck_tutor_pricing",
        ),
        UniqueConstraint("user_id", name="uq_tutors_user_id"),
        {"comment": "老师公开档案，供老师列表和试听选老师使用"},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="老师 ID，供排期和预约引用")
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_tutors_user_id", ondelete="SET NULL"),
        comment="运营绑定的登录账号 ID，未绑定时为空",
    )
    name: Mapped[str] = mapped_column(String(100), comment="前端展示的老师姓名")
    avatar_url: Mapped[str | None] = mapped_column(Text, comment="头像地址，未配置时由前端展示默认头像")
    bio: Mapped[str | None] = mapped_column(Text, comment="面向学员的老师简介")
    specialties: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), server_default=text("'{}'"), comment="擅长方向的标签编码，显示文案由前端翻译",
    )
    is_published: Mapped[bool] = mapped_column(
        server_default=false(), comment="是否公开展示，新档案默认不上架",
    )
    unit_amount: Mapped[int | None] = mapped_column(comment="正式课单节原价，人民币分")
    purchase_enabled: Mapped[bool] = mapped_column(server_default=false(), comment="是否开放正式课购买")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="档案创建时间",
    )
    avatar_key: Mapped[str | None] = mapped_column(
        Text, comment="已审核头像对象键，空时回退原 avatar_url",
    )
    video_key: Mapped[str | None] = mapped_column(
        Text, comment="已审核介绍视频对象键，上架后生成短期播放地址",
    )
    teaching_style: Mapped[str | None] = mapped_column(
        Text, comment="导师主页教学风格",
    )
    target_students: Mapped[str | None] = mapped_column(
        Text, comment="导师主页适合学员群体",
    )
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), server_default=text("'{}'"), comment="导师主页授课语言，旧档案默认空数组",
    )


class TutorApplicationDraft(Base):
    __tablename__ = "tutor_application_drafts"
    __table_args__ = {"comment": "本人未提交的入驻资料，每个账号一份"}

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TutorApplication(Base):
    """每次提交独立保存，审核只更新决定和关联档案。"""

    __tablename__ = "tutor_applications"
    __table_args__ = (
        CheckConstraint("teaching_years BETWEEN 0 AND 100"),
        CheckConstraint("cardinality(specialties) BETWEEN 1 AND 10"),
        CheckConstraint("cardinality(languages) BETWEEN 1 AND 10"),
        CheckConstraint("cardinality(certificate_keys) <= 5"),
        CheckConstraint("""
        (((status = 'pending' AND withdrawn_at IS NULL)
            OR (status = 'withdrawn' AND withdrawn_at IS NOT NULL AND withdrawn_at >= submitted_at))
            AND notification_read_at IS NULL AND reviewer_id IS NULL AND reviewed_at IS NULL
            AND rejection_reason IS NULL AND tutor_id IS NULL)
        OR (withdrawn_at IS NULL AND reviewer_id IS NOT NULL AND reviewer_id <> user_id
            AND reviewed_at IS NOT NULL AND reviewed_at >= submitted_at AND (
                (status = 'approved' AND tutor_id IS NOT NULL AND rejection_reason IS NULL)
                OR (status = 'rejected' AND tutor_id IS NULL AND rejection_reason IS NOT NULL
                    AND length(btrim(rejection_reason)) BETWEEN 1 AND 500)
            ))
    """, name="ck_application_review"),
        Index("uq_tutor_application_active", "user_id", unique=True,
              postgresql_where=text("status IN ('pending', 'approved')")),
        Index("ix_tutor_application_latest", "user_id", text("submitted_at DESC"), text("id DESC")),
        Index("ix_tutor_application_queue", "status", text("submitted_at DESC"), text("id DESC")),
        {"comment": "导师入驻申请及审核快照，每次提交一行，驳回重提新增记录"},
    )

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid4, comment="申请 ID，服务端生成 UUID",
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id"), comment="申请人登录账号，取自当前会话",
    )
    status: Mapped[str] = mapped_column(
        String(16), server_default="pending", comment="pending 待审核，approved 已通过，rejected 已驳回，withdrawn 已撤回",
    )
    real_name: Mapped[str] = mapped_column(
        String(100), comment="真实姓名，仅审核使用",
    )
    contact: Mapped[str] = mapped_column(
        String(150), comment="联系电话或邮箱，仅审核使用",
    )
    nationality: Mapped[str] = mapped_column(
        String(80), comment="国籍，仅审核使用",
    )
    time_zone: Mapped[str] = mapped_column(
        String(64), comment="申请人所在 IANA 时区，用于沟通排课",
    )
    education: Mapped[str] = mapped_column(
        String(200), comment="学历及教育背景，仅审核使用",
    )
    english_level: Mapped[str] = mapped_column(
        String(80), comment="英语水平或考试成绩，仅审核使用",
    )
    teaching_years: Mapped[int] = mapped_column(
        SmallInteger, comment="完整教龄年数，无经验填零",
    )
    experience: Mapped[str] = mapped_column(
        Text, comment="教学经历说明，仅审核使用",
    )
    name: Mapped[str] = mapped_column(
        String(100), comment="导师主页展示名，可与真名不同",
    )
    bio: Mapped[str] = mapped_column(
        Text, comment="公开自我介绍",
    )
    specialties: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), comment="公开擅长方向编码，沿用老师档案标签",
    )
    teaching_style: Mapped[str] = mapped_column(
        Text, comment="公开教学风格",
    )
    target_students: Mapped[str] = mapped_column(
        Text, comment="公开适合的学员群体",
    )
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), comment="公开授课语言列表",
    )
    avatar_key: Mapped[str] = mapped_column(
        Text, comment="头像的私有桶对象键，审核前不可公开读取",
    )
    video_key: Mapped[str | None] = mapped_column(
        Text, comment="可选介绍视频对象键，不存临时链接",
    )
    certificate_keys: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'"), comment="资质证明对象键，最多五份，永不公开",
    )
    agreement_version: Mapped[str] = mapped_column(
        String(64), comment="提交时申请人明确同意的入驻协议版本",
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="服务端收到申请及协议确认的时间",
    )
    reviewer_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), comment="执行审核的管理员账号，保留历史归属",
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="申请人撤回时间")
    notification_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="申请人确认审核通知的时间",
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="审核决定生效时间，待审为空",
    )
    rejection_reason: Mapped[str | None] = mapped_column(
        Text, comment="驳回时必填，申请人可见",
    )
    tutor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tutors.id"), unique=True, comment="通过时创建的导师档案 ID，其他状态为空",
    )
