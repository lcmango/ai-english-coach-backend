from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, Response
from sqlalchemy import select

from app.models.auth import User
from app.models.lesson import LessonBooking, LessonCredit, LessonSlot
from app.models.tutor import Tutor
from app.routers.auth import Database, Token, check_origin, require_user
from app.routers.trial import require_tutor, student_name, tutor_trial_booking_summaries
from app.schemas.lesson import CreateLessonBooking, LessonBookingSummary, LessonCreditSummary, TutorBookingSummary
from app.schemas.trial import TrialSlotSummary
from app.services.lesson import LessonError, booking_rows, lesson_availability_rows, lock_credit, other_tutor_credits, reserve, resolve
from app.services.schedule import CANCELLATION_NOTICE

router = APIRouter(prefix="/api/v1", tags=["正式课预约"])


def slot_summary(slot: LessonSlot) -> TrialSlotSummary:
    return TrialSlotSummary(id=slot.id, starts_at=slot.starts_at, ends_at=slot.ends_at)


def booking_summary(booking: LessonBooking, slot: LessonSlot) -> LessonBookingSummary:
    return LessonBookingSummary(
        id=booking.id, tutor_id=slot.tutor_id, status=booking.status, slot=slot_summary(slot),
        cancellation_deadline=slot.starts_at - CANCELLATION_NOTICE,
        cancelled_at=booking.resolved_at if booking.status == "cancelled" else None,
        meeting_url=slot.meeting_url if booking.status == "confirmed" else None,
    )


def booking_error(error: LessonError) -> HTTPException:
    return HTTPException(error.status, {"code": error.code, "message": str(error)})


@router.get("/lesson-credits", summary="查询我的正式课余额")
def my_credits(response: Response, db: Database, token: Token = None, tutor_id: UUID | None = None) -> LessonCreditSummary:
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    credit = lock_credit(db, user_id) if tutor_id else db.get(LessonCredit, user_id)
    if credit is None:
        return LessonCreditSummary(available=0, frozen=0, consumed=0)
    if tutor_id:
        other = other_tutor_credits(db, user_id, tutor_id)
        return LessonCreditSummary(
            available=credit.available - other.available, frozen=credit.frozen - other.frozen,
            consumed=credit.consumed - other.consumed,
        )
    return LessonCreditSummary.model_validate(credit)


@router.get("/tutors/{tutor_id}/lesson-availability", summary="查询老师未来 21 天的正式课可约时段")
def availability(
    tutor_id: UUID, response: Response, db: Database, token: Token = None,
) -> list[TrialSlotSummary]:
    require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    if not db.scalar(select(Tutor.id).where(Tutor.id == tutor_id, Tutor.is_published.is_(True))):
        raise HTTPException(404, "老师不存在或未上架")
    return [
        TrialSlotSummary(id=slot_id, starts_at=starts_at, ends_at=ends_at)
        for slot_id, starts_at, ends_at in db.execute(lesson_availability_rows(tutor_id))
    ]


@router.post(
    "/lesson-bookings", status_code=201, summary="创建正式课预约",
    responses={200: {"model": LessonBookingSummary, "description": "同键同参数重试"}, 409: {"description": "预约冲突"}},
)
def create_booking(
    payload: CreateLessonBooking, request: Request, response: Response, db: Database,
    request_key: Annotated[UUID, Header(alias="Idempotency-Key")], token: Token = None,
) -> LessonBookingSummary:
    check_origin(request)
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    try:
        booking, slot, created = reserve(db, user_id, payload.slot_id, request_key)
    except LessonError as error:
        raise booking_error(error) from error
    result = booking_summary(booking, slot)
    db.commit()
    if not created:
        response.status_code = 200
    return result


@router.get("/lesson-bookings", summary="查询我的正式课预约")
def my_bookings(response: Response, db: Database, token: Token = None) -> list[LessonBookingSummary]:
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    rows = db.execute(booking_rows().where(LessonBooking.user_id == user_id)
                      .order_by(LessonBooking.created_at.desc(), LessonBooking.id))
    return [booking_summary(*row) for row in rows]


@router.get("/lesson-bookings/{booking_id}", summary="查询我的正式课预约详情")
def my_booking(booking_id: UUID, response: Response, db: Database, token: Token = None) -> LessonBookingSummary:
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    row = db.execute(booking_rows().where(
        LessonBooking.id == booking_id, LessonBooking.user_id == user_id,
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "正式课预约不存在")
    return booking_summary(*row)


@router.post("/lesson-bookings/{booking_id}/cancel", summary="取消我的正式课预约")
def cancel_booking(
    booking_id: UUID, request: Request, response: Response, db: Database, token: Token = None,
) -> LessonBookingSummary:
    check_origin(request)
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    try:
        booking, slot = resolve(db, booking_id, user_id, "student_cancelled", str(user_id))
    except LessonError as error:
        raise booking_error(error) from error
    result = booking_summary(booking, slot)
    db.commit()
    return result


@router.get("/tutor/me/bookings", summary="查询当前老师的试听和正式课课表")
def tutor_schedule(response: Response, db: Database, token: Token = None) -> list[TutorBookingSummary]:
    tutor_id = require_tutor(db, token)
    response.headers["Cache-Control"] = "no-store"
    bookings = [
        TutorBookingSummary(lesson_type="trial", **booking.model_dump())
        for booking in tutor_trial_booking_summaries(db, tutor_id)
    ]

    # 用当前账号绑定的老师过滤正式课。日历使用实际课程起止时间，一节正式课只返回一条。
    rows = db.execute(booking_rows().add_columns(User.display_name, User.username)
                      .join(User, User.id == LessonBooking.user_id).where(LessonSlot.tutor_id == tutor_id))
    bookings.extend(
        TutorBookingSummary(
            id=booking.id, lesson_type="formal", status=booking.status, slot=slot_summary(slot),
            student_display_name=student_name(display_name, username),
            meeting_url=slot.meeting_url if booking.status == "confirmed" else None,
        )
        for booking, slot, display_name, username in rows
    )
    return sorted(bookings, key=lambda booking: (booking.slot.starts_at, booking.lesson_type, booking.id))
