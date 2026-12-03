from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TutorSummary(BaseModel):
    """老师列表公开展示的档案字段。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    avatar_url: str | None
    bio: str | None
    specialties: list[str] = Field(description="擅长方向的标签编码，由前端翻译")
