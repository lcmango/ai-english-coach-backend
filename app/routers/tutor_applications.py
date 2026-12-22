"""导师入驻。账号绑定沿用 tutors.user_id，审核不修改学员登录信息。"""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, select, true
from sqlalchemy.exc import IntegrityError

from app.models.auth import User
from app.models.tutor import Tutor, TutorApplication as Application
from app.routers.admin_auth import ADMIN_PATH, CurrentAdmin
from app.routers.auth import Config, Database, Token, check_origin, require_user
from app.schemas.tutor_application import (
    AdminDetail, Detail, Item, Page, Previews, Profile, Review, Status, Submission, Summary, FileKind, UploadedFile,
)
from app.services import tutor_files
from app.services.auth import now_utc


def private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/v1/tutor-applications", tags=["导师入驻"], dependencies=[Depends(private)])
admin = APIRouter(prefix=f"{ADMIN_PATH}/tutor-applications", tags=["运营后台导师审核"],
                  dependencies=[Depends(private)])
write = [Depends(check_origin)]


def latest(db: Database, user_id: UUID) -> Application | None:
    return db.scalar(select(Application).where(Application.user_id == user_id)
                     .order_by(Application.submitted_at.desc(), Application.id.desc()).limit(1))


def detail(row: Application) -> Detail:
    return Detail(
        **Summary.model_validate(row).model_dump(), profile=Profile.model_validate(row),
        previews=Previews(
            avatar_url=tutor_files.preview(row.avatar_key), video_url=tutor_files.preview(row.video_key),
            certificate_urls=[tutor_files.preview(key) for key in row.certificate_keys],
        ),
    )


def ensure_unbound(db: Database, user_id: UUID):
    if db.scalar(select(Tutor.id).where(Tutor.user_id == user_id)):
        raise HTTPException(409, "账号已绑定导师档案")


def commit(db: Database):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(409, "申请或导师档案已存在") from exc
        raise


def upload_owner(db: Database, token: Token = None) -> UUID:
    # 先鉴权再接收大文件。读取会话后释放数据库连接，避免慢上传占满连接池。
    user_id = require_user(db, token)
    db.rollback()
    return user_id


@router.post(
    "/uploads", summary="上传并校验单份导师入驻材料", dependencies=write,
    openapi_extra={"requestBody": {"required": True, "content": {
        mime: {"schema": {"type": "string", "format": "binary"}}
        for formats in tutor_files.FORMATS.values() for mime in sorted(formats)
    }}},
)
async def upload(request: Request, kind: FileKind, user_id: Annotated[UUID, Depends(upload_owner)]) -> UploadedFile:
    """请求体直接传文件字节，Content-Type 使用实际文件类型。返回值用于后续提交申请。"""
    return await tutor_files.receive(request, user_id, kind)


@router.get("/me", summary="查询本人最新申请及材料")
def mine(db: Database, token: Token = None) -> Detail | None:
    row = latest(db, require_user(db, token))
    return detail(row) if row else None


def application_page(db: Database, condition, page: int, page_size: int) -> Page:
    # 总数与列表共用筛选条件，列表不生成附件签名链接。
    total = db.scalar(select(func.count()).select_from(Application).where(condition))
    rows = db.scalars(select(Application).where(condition)
                      .order_by(Application.submitted_at.desc(), Application.id.desc())
                      .offset((page - 1) * page_size).limit(page_size))
    return Page(items=[Item.model_validate(row) for row in rows], total=total)


@router.get("/history", summary="分页查询本人历次入驻申请")
def history(db: Database, token: Token = None,
            page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
            page_size: Annotated[int, Query(ge=1, le=100)] = 20) -> Page:
    """包含最新申请及所有历史状态，按提交时间和 ID 倒序排列。"""
    return application_page(db, Application.user_id == require_user(db, token), page, page_size)


@router.get("/history/{id}", summary="查看本人某次入驻申请及审核结果")
def history_detail(id: UUID, db: Database, token: Token = None) -> Detail:
    """返回该次提交的资料快照和附件预览。非本人申请与不存在的申请均返回 404。"""
    user_id = require_user(db, token)
    row = db.scalar(select(Application).where(Application.id == id, Application.user_id == user_id))
    if not row:
        raise HTTPException(404, "申请不存在")
    return detail(row)


@router.post("", status_code=201, summary="首次申请或驳回后重新提交", dependencies=write)
def submit(data: Submission, db: Database, settings: Config, token: Token = None) -> Summary:
    user_id = require_user(db, token)
    if data.agreement_version != settings.tutor_agreement_version:
        raise HTTPException(409, "协议已更新，请重新确认")
    ensure_unbound(db, user_id)
    previous = latest(db, user_id)
    if previous and previous.status != "rejected":
        raise HTTPException(409, "已有待审或已通过的申请")

    # 桶内归档期间不持有账号行锁。仅允许复用上次驳回的同类附件。
    values = data.model_dump(exclude={"agreement_accepted"})
    values["avatar_key"] = tutor_files.archive(
        user_id, "avatar", data.avatar_key, [previous.avatar_key] if previous else [],
    )
    if data.video_key:
        values["video_key"] = tutor_files.archive(
            user_id, "video", data.video_key, [previous.video_key] if previous and previous.video_key else [],
        )
    values["certificate_keys"] = [
        tutor_files.archive(user_id, "certificate", key, previous.certificate_keys if previous else [])
        for key in data.certificate_keys
    ]

    # 同一账号按固定顺序加锁，避免上传期间已有另一份提交或审核完成。
    db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    ensure_unbound(db, user_id)
    if latest(db, user_id) is not previous:
        raise HTTPException(409, "申请状态已变化，请刷新")
    row = Application(user_id=user_id, submitted_at=now_utc(), **values)
    db.add(row)
    commit(db)
    return Summary.model_validate(row)


@admin.get("", summary="按申请人和状态分页查询入驻申请")
def applications(db: Database, account: CurrentAdmin, status: Status | Literal["all"] = "pending",
                 page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
                 page_size: Annotated[int, Query(ge=1, le=100)] = 20,
                 user_id: UUID | None = None) -> Page:
    """默认显示待审队列。追溯同一申请人的历次提交时传 user_id 和 status=all。"""
    condition = true() if status == "all" else Application.status == status
    if user_id is not None:
        condition &= Application.user_id == user_id
    return application_page(db, condition, page, page_size)


@admin.get("/{id}", summary="查看申请快照及私有材料")
def inspect_application(id: UUID, db: Database, account: CurrentAdmin) -> AdminDetail:
    row = db.get(Application, id)
    if not row:
        raise HTTPException(404, "申请不存在")
    return AdminDetail(**detail(row).model_dump(), user_id=row.user_id, reviewer_id=row.reviewer_id)


@admin.post("/{id}/review", summary="审核入驻申请并在通过时绑定导师档案", dependencies=write)
def review(id: UUID, data: Review, db: Database, account: CurrentAdmin) -> Summary:
    user_id = db.scalar(select(Application.user_id).where(Application.id == id))
    if not user_id:
        raise HTTPException(404, "申请不存在")
    if user_id == account.id:
        raise HTTPException(403, "不能审核自己的申请")
    db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    row = db.get(Application, id, with_for_update=True, populate_existing=True)
    if not row or row.status != "pending":
        raise HTTPException(409, "该申请已处理")
    if data.decision == "approved":
        ensure_unbound(db, user_id)
        # 只复制公开字段。定价、购买开关和上架状态使用现有后台流程。
        tutor = Tutor(
            user_id=user_id, name=row.name, bio=row.bio, specialties=row.specialties,
            teaching_style=row.teaching_style, target_students=row.target_students,
            languages=row.languages, avatar_key=row.avatar_key, video_key=row.video_key,
        )
        db.add(tutor)
        db.flush()
        row.tutor_id = tutor.id
    row.status = data.decision
    row.reviewer_id = account.id
    row.reviewed_at = now_utc()
    row.rejection_reason = data.rejection_reason
    commit(db)
    return Summary.model_validate(row)
