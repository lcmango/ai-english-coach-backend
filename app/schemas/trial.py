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
    status: Literal["confirmed"] = "confirmed"
    tutor: TutorSummary
    slot: TrialSlotSummary
    needs: TrialNeeds
    created_at: datetime
    meeting_url: str | None
