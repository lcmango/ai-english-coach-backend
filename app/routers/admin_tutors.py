from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, StrictBool
from sqlalchemy import case, func, literal, select, union_all
from sqlalchemy.orm import aliased

from app.models.lesson import LessonSlot
from app.models.trial import TrialSlot
from app.models.tutor import Tutor
from app.routers.admin_auth import ADMIN_PATH, require_admin
from app.routers.auth import Database, check_origin
from app.schemas.tutor import TutorPricing, TutorWithAvatar
from app.services.auth import now_utc
from app.services.schedule import BOOKING_WINDOW, LESSON_DURATION, SCHEDULE_CELL, TRIAL_DURATION, tutor_is_occupied

router = APIRouter(
    prefix=f"{ADMIN_PATH}/tutors",
    tags=["运营后台老师管理"],
    dependencies=[Depends(require_admin)],
)

Page = Annotated[int, Query(ge=1, le=2_147_483_647)]
PageSize = Annotated[int, Query(ge=1, le=100)]


class TutorItem(TutorWithAvatar):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    is_published: bool


class TutorDetail(TutorItem):
    bio: str | None


class TutorPage(BaseModel):
    items: list[TutorItem]
    total: int


class SlotItem(BaseModel):
    id: UUID
    lesson_type: Literal["trial", "formal"]
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    status: Literal["available", "occupied", "closed", "started", "unpublished", "outside_booking_window"]


class SlotPage(BaseModel):
    items: list[SlotItem]
    total: int


def require_tutor_profile(db: Database, id: UUID) -> Tutor:
    # 管理端使用老师档案 ID，已下架老师仍可查看。
    tutor = db.get(Tutor, id)
    if tutor is None:
        raise HTTPException(404, "老师不存在", headers={"Cache-Control": "no-store"})
    return tutor


@router.get("", summary="分页查询老师")
def list_tutors(
    response: Response, db: Database, page: Page = 1, page_size: PageSize = 20,
    keyword: Annotated[str, Query(max_length=100)] = "", is_published: bool | None = None,
) -> TutorPage:
    response.headers["Cache-Control"] = "no-store"
    filters = []
    if keyword.strip():
        filters.append(Tutor.name.icontains(keyword.strip(), autoescape=True))
    if is_published is not None:
        filters.append(Tutor.is_published == is_published)
    total = db.scalar(select(func.count()).select_from(Tutor).where(*filters)) or 0
    offset = (page - 1) * page_size
    if offset >= total:
        return TutorPage(items=[], total=total)
    tutors = db.scalars(select(Tutor).where(*filters).order_by(Tutor.name, Tutor.id).offset(offset).limit(page_size))
    return TutorPage(items=[TutorItem.model_validate(tutor) for tutor in tutors], total=total)


@router.get("/{id}", summary="查询老师档案")
def tutor_detail(id: UUID, response: Response, db: Database) -> TutorDetail:
    response.headers["Cache-Control"] = "no-store"
    return TutorDetail.model_validate(require_tutor_profile(db, id))


@router.put("/{id}/pricing", summary="设置正式课单价及购课开关")
def update_pricing(id: UUID, data: TutorPricing, request: Request, db: Database) -> TutorDetail:
    check_origin(request)
    # 同一事务更新价格与开关，避免并发修改时只保存其中一个字段。
    tutor = db.get(Tutor, id, with_for_update=True)
    if tutor is None:
        raise HTTPException(404, "老师不存在")
    tutor.unit_amount = data.unit_amount
    tutor.purchase_enabled = data.purchase_enabled
    db.commit()
    return TutorDetail.model_validate(tutor)


class Publication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_published: StrictBool


@router.put("/{id}/publication", summary="上架或下架老师档案")
def publish(id: UUID, data: Publication, request: Request, response: Response, db: Database) -> TutorDetail:
    check_origin(request)
    response.headers["Cache-Control"] = "no-store"
    tutor = db.get(Tutor, id, with_for_update=True)
    if tutor is None:
        raise HTTPException(404, "老师不存在")
    # 上架只控制公开展示，是否可购买仍由单价和购买开关决定。
    tutor.is_published = data.is_published
    db.commit()
    return TutorDetail.model_validate(tutor)


def slot_rows(tutor_id: UUID):
    # 试听直接使用共享开放格；正式课从连续两格派生，并保留已有正式课时段及其原 ID。
    trials = select(
        TrialSlot.id, literal("trial").label("lesson_type"), TrialSlot.starts_at,
        (TrialSlot.starts_at + TRIAL_DURATION).label("ends_at"), TrialSlot.is_open.label("is_open"),
    ).where(TrialSlot.tutor_id == tutor_id)

    next_cell = aliased(TrialSlot)
    formal_ends_at = TrialSlot.starts_at + LESSON_DURATION
    formal = (
        select(
            func.coalesce(LessonSlot.id, TrialSlot.id), literal("formal"),
            func.coalesce(LessonSlot.starts_at, TrialSlot.starts_at),
            func.coalesce(LessonSlot.ends_at, formal_ends_at),
            (
                TrialSlot.is_open.is_(True) & next_cell.is_open.is_(True)
                & (LessonSlot.id.is_(None) | (LessonSlot.ends_at == formal_ends_at))
            ),
        )
        .select_from(TrialSlot)
        .join(LessonSlot, (LessonSlot.tutor_id == TrialSlot.tutor_id)
              & (LessonSlot.starts_at == TrialSlot.starts_at), full=True)
        .outerjoin(next_cell, (next_cell.tutor_id == TrialSlot.tutor_id)
                   & (next_cell.starts_at == TrialSlot.starts_at + SCHEDULE_CELL))
        .where(
            (TrialSlot.tutor_id == tutor_id) | (LessonSlot.tutor_id == tutor_id),
            (next_cell.id.is_not(None) | LessonSlot.id.is_not(None)),
        )
    )
    return union_all(trials, formal).subquery()


@router.get("/{id}/slots", summary="分页查询老师的试听和正式课时段")
def list_slots(
    id: UUID, response: Response, db: Database, page: Page = 1, page_size: PageSize = 20,
    starts_from: Annotated[AwareDatetime | None, Query(description="时段开始时间下界，含边界")] = None,
    ends_before: Annotated[AwareDatetime | None, Query(description="时段结束时间上界，含边界")] = None,
) -> SlotPage:
    if starts_from is not None and ends_before is not None and starts_from >= ends_before:
        raise HTTPException(422, "starts_from 必须早于 ends_before")
    tutor = require_tutor_profile(db, id)
    response.headers["Cache-Control"] = "no-store"

    slots = slot_rows(id)
    filters = []
    if starts_from is not None:
        filters.append(slots.c.starts_at >= starts_from)
    if ends_before is not None:
        filters.append(slots.c.ends_at <= ends_before)
    total = db.scalar(select(func.count()).select_from(slots).where(*filters)) or 0
    offset = (page - 1) * page_size
    if offset >= total:
        return SlotPage(items=[], total=total)

    now = now_utc()
    # 两种课共用占用表。状态按优先级返回，已开始的时段保留作历史查询。
    status = case(
        (slots.c.starts_at <= now, "started"),
        (tutor_is_occupied(id, slots.c.starts_at, slots.c.ends_at), "occupied"),
        (slots.c.is_open.is_not(True), "closed"),
        (literal(not tutor.is_published), "unpublished"),
        (slots.c.starts_at > now + BOOKING_WINDOW, "outside_booking_window"),
        else_="available",
    )
    rows = db.execute(
        select(slots.c.id, slots.c.lesson_type, slots.c.starts_at, slots.c.ends_at, status.label("status"))
        .where(*filters)
        .order_by(slots.c.starts_at.asc(), slots.c.lesson_type, slots.c.id)
        .offset(offset).limit(page_size)
    )
    return SlotPage(items=[SlotItem(**row._mapping) for row in rows], total=total)
