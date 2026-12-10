"""通过受控的服务端数据库连接操作正式课，入口为 python -m app.lesson_admin。"""

import argparse
from uuid import UUID

from pydantic import HttpUrl, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.database import get_engine
from app.models.auth import User
from app.models.lesson import LessonBooking, LessonCredit, LessonCreditEvent, LessonSlot
from app.models.trial import TrialSlot
from app.schemas.trial import CreateTutorTrialSlot
from app.services.auth import lock, now_utc
from app.services.lesson import LessonError, lock_credit, resolve
from app.services.schedule import LESSON_DURATION


def grant(db: Session, args: argparse.Namespace) -> UUID:
    # 发放单号全局去重，同一单号误用于其他学员也不会重复入账。
    lock(db, f"lesson-credit-grant:{args.reference}")
    existing = db.scalar(select(LessonCreditEvent).where(LessonCreditEvent.reference == args.reference))
    if existing is not None:
        if existing.user_id != args.student_id or existing.available_delta != args.quantity:
            raise ValueError("该发放单号已用于其他参数")
        return existing.id
    if db.get(User, args.student_id) is None:
        raise ValueError("学员账号不存在")
    credit = lock_credit(db, args.student_id)
    if credit is None:
        credit = LessonCredit(user_id=args.student_id, available=0, frozen=0, consumed=0)
        db.add(credit)
        db.flush()
    credit.available += args.quantity
    event = LessonCreditEvent(
        user_id=args.student_id, reference=args.reference, phase="grant", actor=args.actor,
        available_delta=args.quantity, frozen_delta=0, consumed_delta=0,
    )
    db.add(event)
    db.flush()
    return event.id


def set_link(db: Session, args: argparse.Namespace) -> UUID:
    starts_at = CreateTutorTrialSlot(starts_at=args.starts_at).starts_at
    if starts_at <= now_utc():
        raise ValueError("开始时间须晚于当前时间")
    meeting_url = str(TypeAdapter(HttpUrl).validate_python(args.meeting_url))
    # 和正式课预约锁同一个起始开放格，避免并发创建两条正式课时段记录。
    cell = db.scalar(select(TrialSlot).where(
        TrialSlot.tutor_id == args.tutor_id, TrialSlot.starts_at == starts_at,
    ).with_for_update())
    if cell is None:
        raise ValueError("该老师没有此时间的共享排期格")
    statement = insert(LessonSlot).values(
        id=cell.id, tutor_id=cell.tutor_id, starts_at=starts_at, ends_at=starts_at + LESSON_DURATION,
        meeting_url=meeting_url,
    )
    return db.scalars(statement.on_conflict_do_update(
        index_elements=[LessonSlot.tutor_id, LessonSlot.starts_at], set_={"meeting_url": meeting_url},
    ).returning(LessonSlot.id)).one()


def settle(db: Session, args: argparse.Namespace) -> UUID:
    user_id = db.scalar(select(LessonBooking.user_id).where(LessonBooking.id == args.booking_id))
    if user_id is None:
        raise ValueError("正式课预约不存在")
    booking, _ = resolve(db, args.booking_id, user_id, args.outcome, args.actor)
    return booking.id


def nonempty(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 128:
        raise argparse.ArgumentTypeError("请输入 1 至 128 个字符")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description="正式课后台命令")
    commands = parser.add_subparsers(required=True)

    grant_parser = commands.add_parser("grant")
    grant_parser.add_argument("--student-id", type=UUID, required=True)
    grant_parser.add_argument("--quantity", type=int, choices=(1, 4), required=True)
    grant_parser.add_argument("--reference", type=nonempty, required=True)
    grant_parser.add_argument("--actor", type=nonempty, required=True)
    grant_parser.set_defaults(run=grant)

    slot_parser = commands.add_parser("set-link")
    slot_parser.add_argument("--tutor-id", type=UUID, required=True)
    slot_parser.add_argument("--starts-at", required=True)
    slot_parser.add_argument("--meeting-url", required=True)
    slot_parser.set_defaults(run=set_link)

    settle_parser = commands.add_parser("settle")
    settle_parser.add_argument("--booking-id", type=UUID, required=True)
    settle_parser.add_argument("--outcome", choices=("completed", "student_no_show", "tutor_cancelled"), required=True)
    settle_parser.add_argument("--actor", type=nonempty, required=True)
    settle_parser.set_defaults(run=settle)

    args = parser.parse_args()
    try:
        with Session(get_engine()) as db, db.begin():
            result = args.run(db, args)
    except ValidationError:
        parser.exit(1, "操作失败：请检查带时区的开始时间或 HTTP(S) 上课链接。\n")
    except (ValueError, LessonError) as error:
        parser.exit(1, f"操作失败：{error}\n")
    print(result)


if __name__ == "__main__":
    main()
