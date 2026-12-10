from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.trial import TrialSlotSummary

LessonStatus = Literal["confirmed", "cancelled", "completed", "student_no_show"]


class LessonCreditSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    available: int
    frozen: int
    consumed: int


class CreateLessonBooking(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot_id: UUID


class LessonBookingSummary(BaseModel):
    id: UUID
    tutor_id: UUID
    status: LessonStatus
    slot: TrialSlotSummary
    cancellation_deadline: datetime
    cancelled_at: datetime | None
    meeting_url: str | None


class TutorBookingSummary(BaseModel):
    id: UUID
    lesson_type: Literal["trial", "formal"]
    status: LessonStatus
    slot: TrialSlotSummary
    student_display_name: str
    meeting_url: str | None
