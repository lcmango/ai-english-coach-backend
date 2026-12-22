from typing import Annotated

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.tutor import Tutor
from app.schemas.tutor import PublicTutorDetail, TutorSummary
from app.services.tutor_files import preview

router = APIRouter(prefix="/api/v1/tutors", tags=["老师"])


@router.get("", response_model=list[TutorSummary], summary="查询已上架的老师")
def list_tutors(db: Annotated[Session, Depends(get_db)]) -> list[TutorSummary]:
    """公开接口，无需登录。没有已上架老师时返回空数组。"""
    # 同名老师按 ID 排序，确保每次查询的展示顺序一致。
    query = select(Tutor).where(Tutor.is_published.is_(True)).order_by(Tutor.name, Tutor.id)
    return [TutorSummary.model_validate(tutor) for tutor in db.scalars(query)]


@router.get("/{tutor_id}", summary="查询已上架的老师详情")
def tutor_detail(tutor_id: UUID, db: Annotated[Session, Depends(get_db)]) -> PublicTutorDetail:
    tutor = db.scalar(select(Tutor).where(Tutor.id == tutor_id, Tutor.is_published.is_(True)))
    if tutor is None:
        raise HTTPException(404, "老师不存在")
    result = PublicTutorDetail.model_validate(tutor)
    result.video_url = preview(tutor.video_key)
    return result
