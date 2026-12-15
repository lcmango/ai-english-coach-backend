from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.lesson import LessonCreditSummary


class StudentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str | None
    display_name: str | None
    created_at: datetime


class StudentPage(BaseModel):
    items: list[StudentSummary]
    total: int
    page: int
    page_size: int


class StudentDetail(StudentSummary):
    lesson_credits: LessonCreditSummary
