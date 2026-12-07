from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select

from app.models.auth import User
from app.models.trial import TrialBooking, TrialSlot
from app.models.tutor import Tutor
from app.routers.auth import Database, Token, check_origin, require_user
from app.schemas.trial import CreateTrialBooking, TrialBookingSummary, TrialNeeds, TrialSlotSummary, TutorTrialBookingSummary
from app.schemas.tutor import TutorSummary
from app.services.auth import now_utc

router = APIRouter(prefix="/api/v1", tags=["试听预约"])
TRIAL_DURATION = timedelta(minutes=25)
BOOKING_WINDOW = timedelta(days=21)
CANCELLATION_NOTICE = timedelta(hours=24)


def slot_summary(slot: TrialSlot) -> TrialSlotSummary:
    return TrialSlotSummary(id=slot.id, starts_at=slot.starts_at, ends_at=slot.starts_at + TRIAL_DURATION)


def booking_summary(booking: TrialBooking, slot: TrialSlot, tutor: Tutor) -> TrialBookingSummary:
    return TrialBookingSummary(
        id=booking.id,
        status="confirmed" if booking.cancelled_at is None else "cancelled",
        tutor=TutorSummary.model_validate(tutor),
        slot=slot_summary(slot),
        needs=TrialNeeds.model_validate(booking, from_attributes=True),
        created_at=booking.created_at,
        cancellation_deadline=slot.starts_at - CANCELLATION_NOTICE,
        cancelled_at=booking.cancelled_at,
        meeting_url=slot.meeting_url if booking.cancelled_at is None else None,
    )


@router.get("/tutors/{tutor_id}/availability", summary="查询老师未来 21 天的可约时段")
def availability(tutor_id: UUID, db: Database) -> list[TrialSlotSummary]:
    """公开查询只返回未开始、已开放、未被预约的时段。"""
    if not db.scalar(select(Tutor.id).where(Tutor.id == tutor_id, Tutor.is_published.is_(True))):
        raise HTTPException(404, "老师不存在或未上架")

    now = now_utc()
    occupied = select(TrialBooking.id).where(
        TrialBooking.slot_id == TrialSlot.id, TrialBooking.cancelled_at.is_(None),
    ).exists()
    slots = db.scalars(
        select(TrialSlot)
        .where(
            TrialSlot.tutor_id == tutor_id,
            TrialSlot.is_open.is_(True),
            TrialSlot.starts_at > now,
            TrialSlot.starts_at <= now + BOOKING_WINDOW,
            ~occupied,
        )
        .order_by(TrialSlot.starts_at)
    )
    return [slot_summary(slot) for slot in slots]


@router.post(
    "/trial-bookings", status_code=201, summary="创建试听预约",
    responses={200: {"model": TrialBookingSummary, "description": "本人重复提交，返回原预约"}},
)
def create_booking(
    payload: CreateTrialBooking, request: Request, response: Response, db: Database, token: Token = None,
) -> TrialBookingSummary:
    check_origin(request)
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"

    # 创建和取消都先锁定时段，部分唯一索引同时保护数据库的其他写入入口。
    row = db.execute(
        select(TrialSlot, Tutor)
        .join(Tutor, Tutor.id == TrialSlot.tutor_id)
        .where(TrialSlot.id == payload.slot_id)
        .with_for_update(of=TrialSlot)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "试听时段不存在")
    slot, tutor = row

    booking = db.scalar(select(TrialBooking).where(
        TrialBooking.slot_id == slot.id, TrialBooking.cancelled_at.is_(None),
    ))
    if booking is not None and booking.user_id == user_id:
        response.status_code = 200
        return booking_summary(booking, slot, tutor)

    if not tutor.is_published:
        raise HTTPException(404, "试听时段不存在")
    now = now_utc()
    if booking is not None or not slot.is_open or not now < slot.starts_at <= now + BOOKING_WINDOW:
        raise HTTPException(409, "该时段已不可预约，请重新选择")

    booking = TrialBooking(user_id=user_id, slot_id=slot.id, **payload.needs.model_dump())
    db.add(booking)
    db.flush()
    result = booking_summary(booking, slot, tutor)
    db.commit()
    return result


@router.get("/trial-bookings", summary="查询我的试听预约")
def my_bookings(response: Response, db: Database, token: Token = None) -> list[TrialBookingSummary]:
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    rows = db.execute(
        select(TrialBooking, TrialSlot, Tutor)
        .join(TrialSlot, TrialSlot.id == TrialBooking.slot_id)
        .join(Tutor, Tutor.id == TrialSlot.tutor_id)
        .where(TrialBooking.user_id == user_id)
        .order_by(TrialBooking.created_at.desc(), TrialBooking.id)
    )
    return [booking_summary(booking, slot, tutor) for booking, slot, tutor in rows]


@router.get("/tutor/me/trial-bookings", summary="查询当前老师的试听课表")
def tutor_bookings(response: Response, db: Database, token: Token = None) -> list[TutorTrialBookingSummary]:
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    if db.scalar(select(Tutor.id).where(Tutor.user_id == user_id)) is None:
        raise HTTPException(403, "当前账号未绑定老师档案")

    # 通过时段所属老师校验预约归属，每次查询都使用当前账号绑定。
    rows = db.execute(
        select(TrialBooking.id, TrialBooking.cancelled_at, TrialSlot, User.display_name, User.username)
        .join(TrialSlot, TrialSlot.id == TrialBooking.slot_id)
        .join(Tutor, Tutor.id == TrialSlot.tutor_id)
        .join(User, User.id == TrialBooking.user_id)
        .where(Tutor.user_id == user_id)
        .order_by(TrialSlot.starts_at, TrialBooking.created_at, TrialBooking.id)
    )
    return [
        TutorTrialBookingSummary(
            id=booking_id,
            status="confirmed" if cancelled_at is None else "cancelled",
            slot=slot_summary(slot),
            # 旧用户名可能是手机号。没有可公开的名字时使用通用称呼。
            student_display_name=(display_name or "").strip()
            or (username if username and not username.isdecimal() else "学员"),
            meeting_url=slot.meeting_url if cancelled_at is None else None,
        )
        for booking_id, cancelled_at, slot, display_name, username in rows
    ]


@router.get("/trial-bookings/{booking_id}", summary="查询我的试听预约详情")
def my_booking(
    booking_id: UUID, response: Response, db: Database, token: Token = None,
) -> TrialBookingSummary:
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    row = db.execute(
        select(TrialBooking, TrialSlot, Tutor)
        .join(TrialSlot, TrialSlot.id == TrialBooking.slot_id)
        .join(Tutor, Tutor.id == TrialSlot.tutor_id)
        .where(TrialBooking.id == booking_id, TrialBooking.user_id == user_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "预约不存在")
    return booking_summary(*row)


@router.post(
    "/trial-bookings/{booking_id}/cancel", summary="取消我的试听预约",
    responses={409: {"description": "已过自助取消截止时间"}},
)
def cancel_booking(
    booking_id: UUID, request: Request, response: Response, db: Database, token: Token = None,
) -> TrialBookingSummary:
    """距开课至少 24 小时可自助取消。重复请求返回原取消回执。"""
    check_origin(request)
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"

    # 与创建预约使用同一把时段行锁，拿到锁后再读取预约的最新状态。
    slot = db.scalar(
        select(TrialSlot)
        .join(TrialBooking, TrialBooking.slot_id == TrialSlot.id)
        .where(TrialBooking.id == booking_id, TrialBooking.user_id == user_id)
        .with_for_update(of=TrialSlot)
    )
    if slot is None:
        raise HTTPException(404, "预约不存在")

    booking = db.get(TrialBooking, booking_id)
    tutor = db.get(Tutor, slot.tutor_id)
    if booking.cancelled_at is None:
        now = now_utc()
        if now > slot.starts_at - CANCELLATION_NOTICE:
            raise HTTPException(409, "已过自助取消时间")
        # 保留预约历史。取消提交后，该预约不再占用时段。
        booking.cancelled_at = now
    result = booking_summary(booking, slot, tutor)
    db.commit()
    return result
