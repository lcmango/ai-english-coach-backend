from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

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

class LessonCreditGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: Literal[1, 4]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class CreditEvent(BaseModel):
    id: UUID
    booking_id: UUID | None
    reference: str | None
    phase: str
    source: str
    actor: str
    reason: str | None
    available_delta: int
    frozen_delta: int
    consumed_delta: int
    created_at: datetime


class CreditGrantResult(BaseModel):
    event: CreditEvent
    lesson_credits: LessonCreditSummary


class CreditEventPage(BaseModel):
    items: list[CreditEvent]
    total: int
    page: int
    page_size: int
