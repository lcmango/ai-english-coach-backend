from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, DateTime, String, Text, Uuid, false, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class Tutor(Base):
    __tablename__ = "tutors"
    __table_args__ = {"comment": "老师公开档案，供老师列表和试听选老师使用"}

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="老师 ID，供排期和预约引用")
    name: Mapped[str] = mapped_column(String(100), comment="前端展示的老师姓名")
    avatar_url: Mapped[str | None] = mapped_column(Text, comment="头像地址，未配置时由前端展示默认头像")
    bio: Mapped[str | None] = mapped_column(Text, comment="面向学员的老师简介")
    specialties: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), server_default=text("'{}'"), comment="擅长方向的标签编码，显示文案由前端翻译",
    )
    is_published: Mapped[bool] = mapped_column(
        server_default=false(), comment="是否公开展示，新档案默认不上架",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="档案创建时间",
    )
