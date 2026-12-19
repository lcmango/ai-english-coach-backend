from typing import Literal
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.models.auth import User
from app.models.lesson import LessonBooking, LessonCredit, LessonCreditEvent, LessonSlot, TutorLessonOccupancy
from app.models.payment import PurchasedCredit
from app.models.trial import TrialSlot
from app.models.tutor import Tutor
from app.services.auth import lock, now_utc
from app.services.schedule import (
    BOOKING_WINDOW, CANCELLATION_NOTICE, LESSON_DURATION, SCHEDULE_CELL, is_schedule_conflict, tutor_is_occupied,
)

Resolution = Literal["student_cancelled", "tutor_cancelled", "completed", "student_no_show"]


class LessonError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


def unavailable() -> LessonError:
    return LessonError(409, "lesson_slot_unavailable", "该正式课时段已不可预约，请重新选择")


def lock_credit(db: Session, user_id: UUID) -> LessonCredit | None:
    # 先锁学员，再锁时段或预约。账户还不存在时也能和首次发放串行。
    lock(db, f"lesson-credit:{user_id}")
    return db.get(LessonCredit, user_id)


def grant_credit(
    db: Session, user_id: UUID, quantity: int, reference: str, actor: str, reason: str | None = None,
) -> tuple[LessonCreditEvent, LessonCredit, bool]:
    # 先按全局发放单号加锁，再锁学员余额。CLI 和后台接口走同一事务规则。
    lock(db, f"lesson-credit-grant:{reference}")
    existing = db.scalar(select(LessonCreditEvent).where(LessonCreditEvent.reference == reference))
    if existing is not None and (
        existing.user_id != user_id or existing.available_delta != quantity or existing.reason != reason
        or (reason is not None and existing.actor != actor)
    ):
        raise LessonError(409, "lesson_credit_grant_conflict", "该发放单号已用于其他参数")
    if db.get(User, user_id) is None:
        raise LessonError(404, "student_not_found", "学员账号不存在")
    credit = lock_credit(db, user_id)
    if credit is None:
        credit = LessonCredit(user_id=user_id, available=0, frozen=0, consumed=0)
        db.add(credit)
        db.flush()
    if existing is not None:
        # 重试返回原流水和当前余额，余额可能已因后续预约发生变化。
        return existing, credit, False

    credit.available += quantity
    event = LessonCreditEvent(
        user_id=user_id, reference=reference, phase="grant", actor=actor, reason=reason,
        available_delta=quantity, frozen_delta=0, consumed_delta=0,
    )
    db.add(event)
    db.flush()
    return event, credit, True


def booking_rows():
    return select(LessonBooking, LessonSlot).join(LessonSlot, LessonSlot.id == LessonBooking.slot_id)


def lesson_availability_rows(tutor_id: UUID):
    next_cell = aliased(TrialSlot)
    ends_at = TrialSlot.starts_at + LESSON_DURATION
    now = now_utc()
    # 两个连续的半小时开放格才能容纳一节 50 分钟正式课。
    return (
        select(func.coalesce(LessonSlot.id, TrialSlot.id), TrialSlot.starts_at, ends_at)
        .select_from(TrialSlot)
        .join(next_cell, (next_cell.tutor_id == TrialSlot.tutor_id)
              & (next_cell.starts_at == TrialSlot.starts_at + SCHEDULE_CELL))
        .outerjoin(LessonSlot, (LessonSlot.tutor_id == TrialSlot.tutor_id)
                   & (LessonSlot.starts_at == TrialSlot.starts_at))
        .where(
            TrialSlot.tutor_id == tutor_id, TrialSlot.is_open.is_(True), next_cell.is_open.is_(True),
            TrialSlot.starts_at > now, TrialSlot.starts_at <= now + BOOKING_WINDOW,
            (LessonSlot.id.is_(None) | (LessonSlot.ends_at == ends_at)),
            ~tutor_is_occupied(TrialSlot.tutor_id, TrialSlot.starts_at, ends_at),
        )
        .order_by(TrialSlot.starts_at)
    )


def other_tutor_credits(db: Session, user_id: UUID, tutor_id: UUID):
    """其他老师的专属余额不可用。总账户减去这些余额，保留历史通用赠课。"""
    return db.execute(select(
        func.coalesce(func.sum(PurchasedCredit.available), 0).label("available"),
        func.coalesce(func.sum(PurchasedCredit.frozen), 0).label("frozen"),
        func.coalesce(func.sum(PurchasedCredit.consumed), 0).label("consumed"),
    ).where(PurchasedCredit.user_id == user_id, PurchasedCredit.tutor_id != tutor_id)).one()


def choose_batch(db: Session, credit: LessonCredit, tutor_id: UUID) -> PurchasedCredit | None:
    # 持有学员账户锁后，按到账顺序优先用完本老师的课时，尽量保留其他完整包的退款资格。
    batch = db.scalar(select(PurchasedCredit).where(
        PurchasedCredit.user_id == credit.user_id, PurchasedCredit.tutor_id == tutor_id,
        PurchasedCredit.available > 0,
    ).order_by(PurchasedCredit.created_at, PurchasedCredit.number).limit(1).with_for_update())
    if batch is None and credit.available <= other_tutor_credits(db, credit.user_id, tutor_id).available:
        raise LessonError(409, "insufficient_lesson_credits", "该老师可用课时不足")
    return batch


def reserve(db: Session, user_id: UUID, slot_id: UUID, request_key: UUID):
    credit = lock_credit(db, user_id)
    existing = db.execute(booking_rows().where(
        LessonBooking.user_id == user_id, LessonBooking.request_key == request_key,
    )).one_or_none()
    if existing is not None:
        booking, slot = existing
        if booking.slot_id != slot_id:
            source = db.get(TrialSlot, slot_id)
            if source is None or (source.tutor_id, source.starts_at) != (slot.tutor_id, slot.starts_at):
                raise LessonError(409, "idempotency_conflict", "该请求标识已用于其他时段")
        return booking, slot, False

    # 已有正式课时段及预约保留旧 ID；新时段使用开放格 ID，并在首次预约时保存正式课回执数据。
    legacy = db.get(LessonSlot, slot_id)
    source = (
        (TrialSlot.tutor_id == legacy.tutor_id) & (TrialSlot.starts_at == legacy.starts_at)
        if legacy is not None else TrialSlot.id == slot_id
    )
    cell = db.scalar(select(TrialSlot).join(Tutor).where(source, Tutor.is_published.is_(True))
                     .with_for_update(of=TrialSlot))
    if cell is None:
        if legacy is not None:
            raise unavailable()
        raise LessonError(404, "lesson_slot_not_found", "正式课时段不存在")
    if credit is None or credit.available < 1:
        raise LessonError(409, "insufficient_lesson_credits", "可用课时不足")

    batch = choose_batch(db, credit, cell.tutor_id)

    # 和老师批量更新一样按时间从早到晚锁格子，再锁老师，避免关时段与预约交错。
    next_cell = db.scalar(select(TrialSlot).where(
        TrialSlot.tutor_id == cell.tutor_id, TrialSlot.starts_at == cell.starts_at + SCHEDULE_CELL,
    ).with_for_update())
    lock(db, f"tutor-occupancy:{cell.tutor_id}")
    now = now_utc()
    ends_at = cell.starts_at + LESSON_DURATION
    if not cell.is_open or next_cell is None or not next_cell.is_open:
        raise unavailable()
    if not now < cell.starts_at <= now + BOOKING_WINDOW:
        raise unavailable()
    if db.scalar(select(tutor_is_occupied(cell.tutor_id, cell.starts_at, ends_at))):
        raise unavailable()

    slot = db.scalar(select(LessonSlot).where(
        LessonSlot.tutor_id == cell.tutor_id, LessonSlot.starts_at == cell.starts_at,
    ))
    if slot is not None and slot.ends_at != ends_at:
        raise unavailable()
    if slot is None:
        slot = LessonSlot(
            id=cell.id, tutor_id=cell.tutor_id, starts_at=cell.starts_at, ends_at=ends_at,
        )
        db.add(slot)
        db.flush()
    booking = LessonBooking(
        user_id=user_id, slot_id=slot.id, request_key=request_key, payment_no=batch.number if batch else None,
    )
    try:
        db.add(booking)
        db.flush()
        if batch:
            batch.available -= 1
            batch.frozen += 1
        credit.available -= 1
        credit.frozen += 1
        db.add_all([
            LessonCreditEvent(
                user_id=user_id, booking_id=booking.id, phase="freeze", actor=str(user_id),
                available_delta=-1, frozen_delta=1, consumed_delta=0,
            ),
            TutorLessonOccupancy(
                tutor_id=slot.tutor_id, starts_at=slot.starts_at, ends_at=slot.ends_at,
                lesson_booking_id=booking.id,
            ),
        ])
        db.flush()
    except IntegrityError as error:
        if is_schedule_conflict(error):
            raise unavailable() from error
        raise
    return booking, slot, True


def resolve(
    db: Session, booking_id: UUID, user_id: UUID, resolution: Resolution, actor: str,
) -> tuple[LessonBooking, LessonSlot]:
    credit = lock_credit(db, user_id)
    row = db.execute(
        booking_rows().where(LessonBooking.id == booking_id, LessonBooking.user_id == user_id)
        .with_for_update(of=LessonBooking)
    ).one_or_none()
    if row is None:
        raise LessonError(404, "lesson_booking_not_found", "正式课预约不存在")
    booking, slot = row
    if booking.resolution == resolution or (resolution == "student_cancelled" and booking.status == "cancelled"):
        return booking, slot
    if booking.status != "confirmed":
        raise LessonError(409, "lesson_booking_state_conflict", "当前预约状态不能执行此操作")

    now = now_utc()
    if resolution == "student_cancelled" and now > slot.starts_at - CANCELLATION_NOTICE:
        raise LessonError(409, "lesson_cancellation_deadline_passed", "已过自助取消时间")
    cancelled = resolution in ("student_cancelled", "tutor_cancelled")
    if not cancelled and now < slot.ends_at:
        raise LessonError(409, "lesson_booking_state_conflict", "课程结束后才能结算")

    # 预约锁和唯一流水阶段保证每笔冻结只结算一次。取消时一并释放排期。
    if credit is None or credit.frozen < 1:
        raise RuntimeError("Confirmed lesson is missing its frozen credit")
    if booking.payment_no:
        # 取消必须退回预约时的原包，不能挪给同一老师后买的另一包。
        batch = db.get(PurchasedCredit, booking.payment_no, with_for_update=True)
        if not batch or batch.user_id != user_id or batch.tutor_id != slot.tutor_id or batch.frozen < 1:
            raise RuntimeError("Confirmed lesson is missing its purchased credit")
        batch.frozen -= 1
        batch.available += int(cancelled)
        batch.consumed += int(not cancelled)
    credit.frozen -= 1
    credit.available += int(cancelled)
    credit.consumed += int(not cancelled)
    booking.status = "cancelled" if cancelled else resolution
    booking.resolution = resolution
    booking.resolved_at = now
    booking.resolved_by = actor
    db.add(LessonCreditEvent(
        user_id=user_id, booking_id=booking.id, phase="settle", actor=actor,
        available_delta=int(cancelled), frozen_delta=-1, consumed_delta=int(not cancelled),
    ))
    if cancelled:
        db.execute(delete(TutorLessonOccupancy).where(TutorLessonOccupancy.lesson_booking_id == booking.id))
    db.flush()
    return booking, slot
