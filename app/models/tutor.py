from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint, Uuid, false, func, text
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
