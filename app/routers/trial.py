from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.models.auth import User
from app.models.trial import TrialBooking, TrialSlot
from app.models.tutor import Tutor
from app.routers.auth import Database, Token, check_origin, require_user
from app.schemas.trial import (
    CreateTrialBooking, CreateTutorTrialSlot, TrialBookingSummary, TrialNeeds, TrialQuota,
    TrialSlotSummary, TutorTrialBookingSummary, TutorTrialSlotBatch, TutorTrialSlotBatchConflictResponse,
    TutorTrialSlotConflict, TutorTrialSlotSummary,
)
from app.schemas.tutor import TutorSummary
from app.services.auth import lock, now_utc
from app.services.schedule import (
    BOOKING_WINDOW, CANCELLATION_NOTICE, SCHEDULE_CELL, TRIAL_DURATION, is_schedule_conflict, tutor_is_occupied,
)

router = APIRouter(prefix="/api/v1", tags=["试听预约"])
TRIAL_QUOTA = 1


def remaining_trial_quota(db: Database, user_id: UUID) -> int:
    # 所有未取消的预约都占用资格，包括已上完或爽约的历史预约。
    # 只需检查是否存在，兼容规则上线前已有多条预约的账号。
    used = db.scalar(select(select(TrialBooking.id).where(
        TrialBooking.user_id == user_id, TrialBooking.cancelled_at.is_(None),
    ).exists()))
    return 0 if used else TRIAL_QUOTA


def slot_summary(slot: TrialSlot) -> TrialSlotSummary:
    return TrialSlotSummary(id=slot.id, starts_at=slot.starts_at, ends_at=slot.starts_at + TRIAL_DURATION)


def tutor_slot_summary(slot: TrialSlot, is_booked: bool) -> TutorTrialSlotSummary:
    return TutorTrialSlotSummary(
        id=slot.id, starts_at=slot.starts_at, ends_at=slot.starts_at + SCHEDULE_CELL,
        is_open=slot.is_open, is_booked=is_booked,
    )


def cell_occupancy(tutor_id, starts_at):
    # 老师管理的是整格开放时间，正式课可能占用相邻两格。
    return tutor_is_occupied(tutor_id, starts_at, starts_at + SCHEDULE_CELL)


def insert_open_slot(db: Database, tutor_id: UUID, starts_at: datetime) -> TrialSlot | None:
    # 唯一约束处理并发新增，已有时段及上课链接由调用方保留。
    return db.scalars(
        insert(TrialSlot).values(tutor_id=tutor_id, starts_at=starts_at)
        .on_conflict_do_nothing(index_elements=[TrialSlot.tutor_id, TrialSlot.starts_at])
        .returning(TrialSlot)
    ).one_or_none()


def require_tutor(db: Database, token: Token) -> UUID:
    user_id = require_user(db, token)
    tutor_id = db.scalar(select(Tutor.id).where(Tutor.user_id == user_id))
    if tutor_id is None:
        raise HTTPException(403, "当前账号未绑定老师档案")
    return tutor_id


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
    slots = db.scalars(
        select(TrialSlot)
        .where(
            TrialSlot.tutor_id == tutor_id,
            TrialSlot.is_open.is_(True),
            TrialSlot.starts_at > now,
            TrialSlot.starts_at <= now + BOOKING_WINDOW,
            ~tutor_is_occupied(TrialSlot.tutor_id, TrialSlot.starts_at, TrialSlot.starts_at + TRIAL_DURATION),
        )
        .order_by(TrialSlot.starts_at)
    )
    return [slot_summary(slot) for slot in slots]


@router.get("/tutor/me/trial-slots", summary="查询当前老师的共享开放时间")
def tutor_trial_slots(response: Response, db: Database, token: Token = None) -> list[TutorTrialSlotSummary]:
    tutor_id = require_tutor(db, token)
    response.headers["Cache-Control"] = "no-store"
    now = now_utc()
    rows = db.execute(
        select(TrialSlot, cell_occupancy(TrialSlot.tutor_id, TrialSlot.starts_at))
        .where(TrialSlot.tutor_id == tutor_id, TrialSlot.starts_at > now, TrialSlot.starts_at <= now + BOOKING_WINDOW)
        .order_by(TrialSlot.starts_at)
    )
    return [tutor_slot_summary(slot, is_booked) for slot, is_booked in rows]


@router.post("/tutor/me/trial-slots", status_code=201, summary="新增共享开放时间格")
def create_tutor_trial_slot(
    payload: CreateTutorTrialSlot, request: Request, response: Response, db: Database, token: Token = None,
) -> TutorTrialSlotSummary:
    check_origin(request)
    tutor_id = require_tutor(db, token)
    response.headers["Cache-Control"] = "no-store"
    now = now_utc()
    if not now < payload.starts_at <= now + BOOKING_WINDOW:
        raise HTTPException(422, "开始时间须在未来 21 天内")
    slot = insert_open_slot(db, tutor_id, payload.starts_at)
    if slot is None:
        raise HTTPException(409, "该时间已有试听时段")
    result = tutor_slot_summary(slot, bool(db.scalar(select(cell_occupancy(tutor_id, slot.starts_at)))))
    db.commit()
    return result


@router.patch(
    "/tutor/me/trial-slots", summary="批量保存共享开放时间",
    responses={409: {"model": TutorTrialSlotBatchConflictResponse, "description": "整批回滚，返回冲突时段"}},
)
def save_tutor_trial_slots(
    payload: TutorTrialSlotBatch, request: Request, response: Response, db: Database, token: Token = None,
) -> list[TutorTrialSlotSummary]:
    check_origin(request)
    tutor_id = require_tutor(db, token)
    response.headers["Cache-Control"] = "no-store"
    # 同一老师的批次串行处理，包含尚未有数据库记录、无法加行锁的格子。
    lock(db, f"tutor-trial-slots:{tutor_id}")
    conflicts = []
    results = []
    for change in sorted(payload.changes, key=lambda item: item.starts_at):
        starts_at = change.starts_at
        now = now_utc()
        if starts_at <= now or starts_at > now + BOOKING_WINDOW:
            reason = "started" if starts_at <= now else "outside_booking_window"
            conflicts.append(TutorTrialSlotConflict(starts_at=starts_at, reason=reason))
            continue

        # 已有时段与学生预约共用行锁。新增时若遇到并发插入，则锁住对方刚创建的时段。
        locked_slot = (
            select(TrialSlot).where(TrialSlot.tutor_id == tutor_id, TrialSlot.starts_at == starts_at).with_for_update()
        )
        slot = db.scalar(locked_slot)
        if slot is None and change.is_open:
            slot = insert_open_slot(db, tutor_id, starts_at)
            if slot is None:
                slot = db.scalars(locked_slot).one()
        if slot is None:
            continue

        if starts_at <= now_utc():
            conflicts.append(TutorTrialSlotConflict(starts_at=starts_at, reason="started"))
            continue
        is_booked = bool(db.scalar(select(cell_occupancy(slot.tutor_id, slot.starts_at))))
        if slot.is_open != change.is_open and is_booked:
            conflicts.append(TutorTrialSlotConflict(starts_at=starts_at, reason="booked"))
            continue
        slot.is_open = change.is_open
        results.append(tutor_slot_summary(slot, is_booked))

    if conflicts:
        # 连同本批已插入的时段一起回滚，客户端收到冲突时可以安全重试。
        db.rollback()
        raise HTTPException(409, detail=jsonable_encoder({
            "message": "部分时段无法保存，已撤销本次全部修改",
            "conflicts": conflicts,
        }))
    db.commit()
    return results


@router.post("/tutor/me/trial-slots/{slot_id}/close", summary="关闭未被占用的开放时间格")
def close_tutor_trial_slot(
    slot_id: UUID, request: Request, response: Response, db: Database, token: Token = None,
) -> TutorTrialSlotSummary:
    return set_tutor_trial_slot_state(slot_id, request, response, db, token, is_open=False)


@router.post("/tutor/me/trial-slots/{slot_id}/reopen", summary="重新开放共享时间格")
def reopen_tutor_trial_slot(
    slot_id: UUID, request: Request, response: Response, db: Database, token: Token = None,
) -> TutorTrialSlotSummary:
    return set_tutor_trial_slot_state(slot_id, request, response, db, token, is_open=True)


def set_tutor_trial_slot_state(
    slot_id: UUID, request: Request, response: Response, db: Database, token: Token, *, is_open: bool,
) -> TutorTrialSlotSummary:
    check_origin(request)
    tutor_id = require_tutor(db, token)
    response.headers["Cache-Control"] = "no-store"
    # 与学员创建和取消预约共用时段行锁。等待并拿到锁后才查询预约状态。
    slot = db.scalar(
        select(TrialSlot).where(TrialSlot.id == slot_id, TrialSlot.tutor_id == tutor_id).with_for_update()
    )
    if slot is None:
        raise HTTPException(404, "试听时段不存在")
    is_booked = bool(db.scalar(select(cell_occupancy(slot.tutor_id, slot.starts_at))))
    # 同一状态的请求可安全重试，并返回当前的预约状态。
    if slot.is_open != is_open:
        now = now_utc()
        if is_booked or slot.starts_at <= now:
            raise HTTPException(409, "已开始或已被预约的时段不能修改")
        if is_open and slot.starts_at > now + BOOKING_WINDOW:
            raise HTTPException(409, "只能重新开放未来 21 天内的时段")
        # 只修改开放状态。原时段 ID、上课链接和历史预约均保留。
        slot.is_open = is_open
    result = tutor_slot_summary(slot, is_booked)
    db.commit()
    return result


@router.post(
    "/trial-bookings", status_code=201, summary="创建试听预约",
    responses={
        200: {"model": TrialBookingSummary, "description": "本人重复提交，返回原预约"},
        409: {"description": "试听次数已用完或时段不可预约"},
    },
)
def create_booking(
    payload: CreateTrialBooking, request: Request, response: Response, db: Database, token: Token = None,
) -> TrialBookingSummary:
    check_origin(request)
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"

    # 创建和取消固定先锁学员，再锁时段。学员锁防止跨时段并发预约超额。
    lock(db, f"student-trial-booking:{user_id}")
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
    if remaining_trial_quota(db, user_id) == 0:
        raise HTTPException(409, {"code": "trial_quota_exhausted", "message": "试听次数已用完"})
    # 学员和时段锁之后再获取老师排期锁，与正式课预约使用同一顺序。
    lock(db, f"tutor-occupancy:{tutor.id}")
    now = now_utc()
    if booking is not None or not slot.is_open or not now < slot.starts_at <= now + BOOKING_WINDOW:
        raise HTTPException(409, "该时段已不可预约，请重新选择")
    if db.scalar(select(tutor_is_occupied(tutor.id, slot.starts_at, slot.starts_at + TRIAL_DURATION))):
        raise HTTPException(409, "该时段已不可预约，请重新选择")

    booking = TrialBooking(user_id=user_id, slot_id=slot.id, **payload.needs.model_dump())
    db.add(booking)
    try:
        # 数据库触发器在同一事务登记试听占用。
        db.flush()
    except IntegrityError as error:
        if is_schedule_conflict(error):
            raise HTTPException(409, "该时段已不可预约，请重新选择") from error
        raise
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
    tutor_id = require_tutor(db, token)
    response.headers["Cache-Control"] = "no-store"
    return tutor_trial_booking_summaries(db, tutor_id)


def student_name(display_name: str | None, username: str | None) -> str:
    # 旧用户名可能是手机号。没有可公开的名字时使用通用称呼。
    return (display_name or "").strip() or (username if username and not username.isdecimal() else "学员")


def tutor_trial_booking_summaries(db: Database, tutor_id: UUID) -> list[TutorTrialBookingSummary]:
    rows = db.execute(
        select(TrialBooking.id, TrialBooking.cancelled_at, TrialSlot, User.display_name, User.username)
        .join(TrialSlot, TrialSlot.id == TrialBooking.slot_id)
        .join(User, User.id == TrialBooking.user_id)
        .where(TrialSlot.tutor_id == tutor_id)
        .order_by(TrialSlot.starts_at, TrialBooking.created_at, TrialBooking.id)
    )
    return [
        TutorTrialBookingSummary(
            id=booking_id,
            status="confirmed" if cancelled_at is None else "cancelled",
            slot=slot_summary(slot),
            student_display_name=student_name(display_name, username),
            meeting_url=slot.meeting_url if cancelled_at is None else None,
        )
        for booking_id, cancelled_at, slot, display_name, username in rows
    ]


@router.get("/trial-bookings/quota", summary="查询我的试听次数")
def my_trial_quota(response: Response, db: Database, token: Token = None) -> TrialQuota:
    user_id = require_user(db, token)
    response.headers["Cache-Control"] = "no-store"
    return TrialQuota(limit=TRIAL_QUOTA, remaining=remaining_trial_quota(db, user_id))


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

    # 与创建预约保持同一加锁顺序，取消提交后才能重新使用试听资格。
    lock(db, f"student-trial-booking:{user_id}")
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
        # 保留预约历史。取消提交时同时释放时段和该预约占用的资格。
        booking.cancelled_at = now
    result = booking_summary(booking, slot, tutor)
    db.commit()
    return result
