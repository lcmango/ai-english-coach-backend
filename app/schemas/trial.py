from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.schemas.tutor import TutorSummary


class TrialSlotSummary(BaseModel):
    id: UUID
    starts_at: datetime
    ends_at: datetime


class CreateTutorTrialSlot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starts_at: AwareDatetime

    @field_validator("starts_at")
    @classmethod
    def validate_start_grid(cls, value: datetime) -> datetime:
        # 按 UTC 检查时间网格，与数据库约束一致。
        start = value.astimezone(timezone.utc)
        if start.minute not in (0, 30) or start.second or start.microsecond:
            raise ValueError("开始时间须落在 UTC 整点或半点")
        return start


class TutorTrialSlotSummary(TrialSlotSummary):
    is_open: bool
    is_booked: bool


class TutorTrialSlotChange(CreateTutorTrialSlot):
    is_open: StrictBool


class TutorTrialSlotBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[TutorTrialSlotChange] = Field(min_length=1, max_length=100)

    @field_validator("changes")
    @classmethod
    def require_distinct_starts(cls, changes: list[TutorTrialSlotChange]) -> list[TutorTrialSlotChange]:
        # 每项时间已转成 UTC，同一时刻用不同偏移量提交也属于重复。
        if len({change.starts_at for change in changes}) != len(changes):
            raise ValueError("同一开始时间只能提交一次")
        return changes


class TutorTrialSlotConflict(BaseModel):
    starts_at: datetime
    reason: Literal["booked", "started", "outside_booking_window"]


class TutorTrialSlotBatchConflictDetail(BaseModel):
    message: str
    conflicts: list[TutorTrialSlotConflict]


class TutorTrialSlotBatchConflictResponse(BaseModel):
    detail: TutorTrialSlotBatchConflictDetail


class TrialNeeds(BaseModel):
    audience: Literal["child", "adult"]
    level: int = Field(ge=0, le=2, strict=True)
    goal: int = Field(ge=0, le=5, strict=True)


class CreateTrialBooking(BaseModel):
    slot_id: UUID
    needs: TrialNeeds


class TrialQuota(BaseModel):
    limit: int = Field(description="每个学员账号的免费试听次数上限")
    remaining: int = Field(description="当前可用于新建试听预约的次数")


class TrialBookingSummary(BaseModel):
    id: UUID
    status: Literal["confirmed", "cancelled"]
    tutor: TutorSummary
    slot: TrialSlotSummary
    needs: TrialNeeds
    created_at: datetime
    cancellation_deadline: datetime = Field(description="最晚自助取消时间，等于开课时间减去 24 小时，含截止时刻")
    cancelled_at: datetime | None = Field(description="取消时间，未取消时为空")
    meeting_url: str | None


class TutorTrialBookingSummary(BaseModel):
    id: UUID
    status: Literal["confirmed", "cancelled"]
    slot: TrialSlotSummary
    student_display_name: str
    meeting_url: str | None
