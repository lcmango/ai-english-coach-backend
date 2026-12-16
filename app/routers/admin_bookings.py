from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import case, func, literal, select, union_all

from app.models.auth import User
from app.models.lesson import LessonBooking, LessonSlot
from app.models.trial import TrialBooking, TrialSlot
from app.models.tutor import Tutor
from app.routers.admin_auth import ADMIN_PATH, require_admin
from app.routers.auth import Database
from app.routers.trial import student_name
from app.services.schedule import TRIAL_DURATION

router = APIRouter(
    prefix=f"{ADMIN_PATH}/bookings",
    tags=["运营后台预约管理"],
    dependencies=[Depends(require_admin)],
)

LessonType = Literal["trial", "formal"]
BookingStatus = Literal["confirmed", "cancelled", "completed", "student_no_show"]


class BookingItem(BaseModel):
    id: UUID
    lesson_type: LessonType
    student_id: UUID
    student_name: str
    tutor_id: UUID
    tutor_name: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    status: BookingStatus


class BookingPage(BaseModel):
    items: list[BookingItem]
    total: int


class BookingDetail(BookingItem):
    meeting_url: str | None
    cancelled_by: Literal["student", "tutor"] | None
    cancelled_at: AwareDatetime | None
    settlement_result: Literal["completed", "student_no_show"] | None


def trial_rows():
    # 试听只记录取消时间。过了结束时间也不自动算作完课。
    return select(
        TrialBooking.id, literal("trial").label("lesson_type"), TrialBooking.user_id.label("student_id"),
        TrialSlot.tutor_id, TrialSlot.starts_at, (TrialSlot.starts_at + TRIAL_DURATION).label("ends_at"),
        case((TrialBooking.cancelled_at.is_not(None), "cancelled"), else_="confirmed").label("status"),
    ).join(TrialSlot, TrialSlot.id == TrialBooking.slot_id)


def formal_rows():
    return select(
        LessonBooking.id, literal("formal").label("lesson_type"), LessonBooking.user_id.label("student_id"),
        LessonSlot.tutor_id, LessonSlot.starts_at, LessonSlot.ends_at, LessonBooking.status,
    ).join(LessonSlot, LessonSlot.id == LessonBooking.slot_id)


def with_booking_names(rows):
    return (
        select(rows, User.display_name, User.username, Tutor.name.label("tutor_name"))
        .join(User, User.id == rows.c.student_id)
        .join(Tutor, Tutor.id == rows.c.tutor_id)
    )


def booking_item(row) -> BookingItem:
    return BookingItem(
        id=row.id, lesson_type=row.lesson_type,
        student_id=row.student_id, student_name=student_name(row.display_name, row.username),
        tutor_id=row.tutor_id, tutor_name=row.tutor_name,
        starts_at=row.starts_at, ends_at=row.ends_at, status=row.status,
    )


@router.get("", summary="分页查询试听和正式课预约")
def list_bookings(
    response: Response, db: Database,
    page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    starts_from: Annotated[AwareDatetime | None, Query(description="最早上课开始时间，含边界")] = None,
    starts_before: Annotated[AwareDatetime | None, Query(description="最晚上课开始时间，不含边界")] = None,
    lesson_type: LessonType | None = None,
    status: BookingStatus | None = None,
    student_id: UUID | None = None,
    tutor_id: UUID | None = None,
) -> BookingPage:
    if starts_from is not None and starts_before is not None and starts_from >= starts_before:
        raise HTTPException(422, "starts_from 必须早于 starts_before")
    response.headers["Cache-Control"] = "no-store"

    rows = union_all(trial_rows(), formal_rows()).subquery()
    filters = []
    if starts_from is not None:
        filters.append(rows.c.starts_at >= starts_from)
    if starts_before is not None:
        filters.append(rows.c.starts_at < starts_before)
    for column, value in (
        (rows.c.lesson_type, lesson_type), (rows.c.status, status),
        (rows.c.student_id, student_id), (rows.c.tutor_id, tutor_id),
    ):
        if value is not None:
            filters.append(column == value)

    # 两种预约合并后统一筛选、计数和分页，跨课型排序时补足唯一排序键。
    total = db.scalar(select(func.count()).select_from(rows).where(*filters)) or 0
    offset = (page - 1) * page_size
    if offset >= total:
        return BookingPage(items=[], total=total)

    bookings = db.execute(
        with_booking_names(rows)
        .where(*filters)
        .order_by(rows.c.starts_at.desc(), rows.c.lesson_type, rows.c.id.desc())
        .offset(offset).limit(page_size)
    )
    return BookingPage(items=[booking_item(row) for row in bookings], total=total)


@router.get("/{lesson_type}/{id}", summary="查询试听或正式课预约详情")
def booking_detail(lesson_type: LessonType, id: UUID, response: Response, db: Database) -> BookingDetail:
    # URL 已指定课型，只查对应预约表。试听历史没有记录取消方或结算结果。
    if lesson_type == "trial":
        rows = trial_rows().add_columns(
            TrialSlot.meeting_url, TrialBooking.cancelled_at, literal(None).label("resolution"),
        ).where(TrialBooking.id == id).subquery()
    else:
        rows = formal_rows().add_columns(
            LessonSlot.meeting_url,
            case((LessonBooking.status == "cancelled", LessonBooking.resolved_at)).label("cancelled_at"),
            LessonBooking.resolution,
        ).where(LessonBooking.id == id).subquery()

    row = db.execute(with_booking_names(rows)).one_or_none()
    if row is None:
        raise HTTPException(404, "预约不存在", headers={"Cache-Control": "no-store"})

    cancelled_by = None
    settlement_result = None
    if row.status == "cancelled":
        cancelled_by = {"student_cancelled": "student", "tutor_cancelled": "tutor"}.get(row.resolution)
    elif row.resolution in ("completed", "student_no_show"):
        settlement_result = row.resolution

    response.headers["Cache-Control"] = "no-store"
    return BookingDetail(
        **booking_item(row).model_dump(), meeting_url=row.meeting_url,
        cancelled_by=cancelled_by, cancelled_at=row.cancelled_at, settlement_result=settlement_result,
    )
