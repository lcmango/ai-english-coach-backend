"""入驻输入和响应分开定义，公开档案不得直接序列化申请记录。"""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, create_model, field_validator, model_validator

Status = Literal["pending", "approved", "rejected", "withdrawn"]
Tag = Annotated[str, StringConstraints(min_length=1, max_length=50)]
Key = Annotated[str, StringConstraints(min_length=1, max_length=256)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)


FileKind = Literal["avatar", "video", "certificate"]


class UploadedFile(BaseModel):
    key: Key = Field(description="后端已校验的临时对象键，提交申请时原样传回")


class Profile(Input):
    model_config = ConfigDict(from_attributes=True)

    real_name: str = Field(max_length=100, description="真实姓名，仅审核使用")
    contact: str = Field(max_length=150, description="电话或邮箱，仅审核使用")
    nationality: str = Field(max_length=80, description="国籍")
    time_zone: str = Field(max_length=64, description="IANA 时区名")
    education: str = Field(max_length=200, description="教育背景")
    english_level: str = Field(max_length=80, description="英语水平")
    teaching_years: int = Field(strict=True, ge=0, le=100, description="完整教龄年数")
    experience: str = Field(max_length=4000, description="教学经历，仅审核使用")
    name: str = Field(max_length=100, description="公开展示名")
    bio: str = Field(max_length=2000, description="个人介绍")
    specialties: list[Tag] = Field(min_length=1, max_length=10, description="擅长方向编码")
    teaching_style: str = Field(max_length=1000, description="教学风格")
    target_students: str = Field(max_length=1000, description="适合学员")
    languages: list[Tag] = Field(min_length=1, max_length=10, description="授课语言")
    avatar_key: Key = Field(description="头像对象键")
    video_key: Key | None = Field(None, description="选填介绍视频对象键")
    certificate_keys: list[Key] = Field(default_factory=list, max_length=5, description="资质文件对象键")
    agreement_version: str = Field(max_length=64, description="本次签署的协议版本")

    @field_validator("time_zone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("无效时区") from exc
        return value

    @field_validator("specialties", "languages", "certificate_keys")
    @classmethod
    def distinct(cls, values):
        return list(dict.fromkeys(values))


# 只放宽字段是否必填，沿用正式资料的长度、时区和列表校验。
# 保存时排除未提供的字段，协议同意只在正式提交时接收。
Draft = create_model(
    "Draft", __base__=Profile,
    **{name: (field.rebuild_annotation(), None) for name, field in Profile.model_fields.items()},
)


class Submission(Profile):
    agreement_accepted: StrictBool = Field(description="每次提交均须重新确认入驻协议")

    @field_validator("agreement_accepted")
    @classmethod
    def accepted(cls, value):
        if not value:
            raise ValueError("请同意入驻协议")
        return value


class Review(Input):
    decision: Literal["approved", "rejected"]
    rejection_reason: str | None = Field(None, max_length=500, description="驳回时必填，申请人可见")

    @model_validator(mode="after")
    def check_reason(self):
        if (self.decision == "rejected") != (self.rejection_reason is not None):
            raise ValueError("仅驳回时需要填写原因")
        return self


class Summary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    status: Status
    submitted_at: datetime
    withdrawn_at: datetime | None
    reviewed_at: datetime | None
    rejection_reason: str | None
    tutor_id: UUID | None


class Item(Summary):
    name: str
    teaching_years: int


class Page(BaseModel):
    items: list[Item]
    total: int


class Previews(BaseModel):
    avatar_url: str
    video_url: str | None
    certificate_urls: list[str]


class Detail(Summary):
    profile: Profile
    previews: Previews


class AdminDetail(Detail):
    user_id: UUID
    reviewer_id: UUID | None
