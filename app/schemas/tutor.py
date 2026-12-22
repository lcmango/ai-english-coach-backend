from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TutorPricing(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    unit_amount: int | None = Field(strict=True, ge=1, le=2_147_483_647, description="正式课单节原价，人民币分")
    purchase_enabled: bool = Field(strict=True, description="是否开放正式课购买")

    @model_validator(mode="after")
    def validate_price(self):
        # 允许暂停销售时保留原价，重新开放时必须有有效单价。
        if self.purchase_enabled and self.unit_amount is None:
            raise ValueError("开放购课前请配置单节课价格")
        return self


class TutorWithAvatar(TutorPricing):
    """新档案按需签发头像地址，保留旧档案已有的外部地址。"""

    avatar_url: str | None

    @model_validator(mode="wrap")
    @classmethod
    def resolve_avatar(cls, source, handler):
        result = handler(source)
        if getattr(source, "avatar_key", None):
            from app.services.tutor_files import preview
            result.avatar_url = preview(source.avatar_key)
        return result


class TutorSummary(TutorWithAvatar):
    """老师列表公开展示的档案字段。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    bio: str | None
    specialties: list[str] = Field(description="擅长方向的标签编码，由前端翻译")


class PublicTutorDetail(TutorSummary):
    teaching_style: str | None = Field(description="教学风格")
    target_students: str | None = Field(description="适合学员")
    languages: list[str] = Field(description="授课语言")
    video_url: str | None = Field(None, description="介绍视频播放地址，有效期十分钟")
