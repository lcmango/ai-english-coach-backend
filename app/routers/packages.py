"""商品归属由路径确定。下架替代物理删除，已售课时和历史支付记录始终可查。"""
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import select

from app.models.payment import LessonPackage
from app.models.tutor import Tutor
from app.routers.admin_auth import ADMIN_PATH, CurrentAdmin
from app.routers.auth import Database, check_origin
from app.schemas.payment import LessonQuote, PackageInput, PackageView
from app.services.payment import quote_lessons

router = APIRouter(tags=["正式课时包"])
PACKAGES = "/tutors/{tutor_id}/lesson-packages"


def packages(tutor_id: UUID):
    return select(LessonPackage).where(LessonPackage.tutor_id == tutor_id).order_by(
        LessonPackage.quantity, LessonPackage.id,
    )


@router.get("/api/v1" + PACKAGES, summary="老师在售课时包")
def public_packages(tutor_id: UUID, db: Database, response: Response) -> list[PackageView]:
    response.headers["Cache-Control"] = "no-store"
    query = packages(tutor_id).join(Tutor).where(
        Tutor.is_published.is_(True), Tutor.purchase_enabled.is_(True), LessonPackage.is_active.is_(True),
    )
    return [PackageView.model_validate(row) for row in db.scalars(query)]


@router.get("/api/v1" + PACKAGES + "/quote", summary="自由选课试算，不创建支付单")
def preview_lessons(
    tutor_id: UUID, db: Database, response: Response, quantity: int = Query(ge=1, le=10000),
) -> LessonQuote:
    # 试算只用于展示。价格或上下架状态可能随时变化，前端应以最终下单响应再次核对。
    response.headers["Cache-Control"] = "no-store"
    return quote_lessons(db, tutor_id, quantity)


@router.get(ADMIN_PATH + PACKAGES, summary="管理老师全部课时包")
def list_packages(tutor_id: UUID, db: Database, admin: CurrentAdmin, response: Response) -> list[PackageView]:
    response.headers["Cache-Control"] = "no-store"
    return [PackageView.model_validate(row) for row in db.scalars(packages(tutor_id))]


@router.post(ADMIN_PATH + PACKAGES, status_code=201, summary="创建课时包")
def create_package(tutor_id: UUID, data: PackageInput, db: Database, admin: CurrentAdmin, request: Request) -> PackageView:
    check_origin(request)
    if db.scalar(select(Tutor.id).where(Tutor.id == tutor_id)) is None:
        raise HTTPException(404, "老师不存在")
    row = LessonPackage(tutor_id=tutor_id, **data.model_dump())
    db.add(row)
    db.commit()
    return PackageView.model_validate(row)


@router.put(ADMIN_PATH + PACKAGES + "/{product_id}", summary="完整更新课时包、调价或上下架")
def update_package(tutor_id: UUID, product_id: UUID, data: PackageInput, db: Database,
                   admin: CurrentAdmin, request: Request) -> PackageView:
    check_origin(request)
    row = db.get(LessonPackage, product_id, with_for_update=True)
    if not row or row.tutor_id != tutor_id:
        raise HTTPException(404, "课时包不存在")
    for name, value in data.model_dump().items():
        setattr(row, name, value)
    db.commit()
    return PackageView.model_validate(row)
