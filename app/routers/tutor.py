from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.tutor import Tutor
from app.schemas.tutor import TutorSummary

router = APIRouter(prefix="/api/v1/tutors", tags=["老师"])


@router.get("", response_model=list[TutorSummary], summary="查询已上架的老师")
def list_tutors(db: Annotated[Session, Depends(get_db)]) -> list[TutorSummary]:
    """公开接口，无需登录。没有已上架老师时返回空数组。"""
    # 同名老师按 ID 排序，确保每次查询的展示顺序一致。
    query = select(Tutor).where(Tutor.is_published.is_(True)).order_by(Tutor.name, Tutor.id)
    return [TutorSummary.model_validate(tutor) for tutor in db.scalars(query)]
