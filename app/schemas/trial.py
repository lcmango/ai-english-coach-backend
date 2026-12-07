from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.tutor import TutorSummary


class TrialSlotSummary(BaseModel):
    id: UUID
    starts_at: datetime
    ends_at: datetime


class TrialNeeds(BaseModel):
    audience: Literal["child", "adult"]
    level: int = Field(ge=0, le=2, strict=True)
    goal: int = Field(ge=0, le=5, strict=True)


class CreateTrialBooking(BaseModel):
    slot_id: UUID
    needs: TrialNeeds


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
