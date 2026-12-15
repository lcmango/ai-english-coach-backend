from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select

from app.models.auth import AdminMembership, User
from app.models.lesson import LessonCredit
from app.models.tutor import Tutor
from app.routers.admin_auth import ADMIN_PATH, require_admin
from app.routers.auth import Database
from app.schemas.lesson import LessonCreditSummary
from app.schemas.student import StudentDetail, StudentPage, StudentSummary

router = APIRouter(
    prefix=f"{ADMIN_PATH}/students",
    tags=["运营后台学员管理"],
    dependencies=[Depends(require_admin)],
)


def student_account():
    # 当前学员没有独立身份表。绑定老师档案或后台角色的账号不进入学员管理。
    # 用同一个条件约束列表、搜索总数和详情，避免分页总数与可见记录不一致。
    return (
        ~select(Tutor.id).where(Tutor.user_id == User.id).exists()
        & ~select(AdminMembership.user_id).where(AdminMembership.user_id == User.id).exists()
    )


@router.get("", summary="分页查询学员")
def list_students(
    response: Response,
    db: Database,
    page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    keyword: Annotated[str, Query(max_length=32)] = "",
) -> StudentPage:
    response.headers["Cache-Control"] = "no-store"
    keyword = keyword.strip()
    account_filter = student_account()
    students = select(User.id, User.username, User.display_name, User.created_at).where(account_filter)
    count = select(func.count()).select_from(User).where(account_filter)
    if keyword:
        # 用户名按字面子串搜索，避免把用户名中的下划线当作 SQL 通配符。
        matches = User.username.icontains(keyword, autoescape=True)
        students = students.where(matches)
        count = count.where(matches)

    total = db.scalar(count) or 0
    offset = (page - 1) * page_size
    if offset >= total:
        return StudentPage(items=[], total=total, page=page, page_size=page_size)

    # 注册时间相同的账号按 ID 排序，确保分页顺序确定。
    rows = db.execute(students.order_by(User.created_at.desc(), User.id.desc()).offset(offset).limit(page_size))
    return StudentPage(
        items=[StudentSummary.model_validate(row) for row in rows],
        total=total, page=page, page_size=page_size,
    )


@router.get("/{id}", summary="查询学员资料和正式课余额")
def student_detail(id: UUID, response: Response, db: Database) -> StudentDetail:
    row = db.execute(
        select(User.id, User.username, User.display_name, User.created_at,
               LessonCredit.available, LessonCredit.frozen, LessonCredit.consumed)
        .outerjoin(LessonCredit, LessonCredit.user_id == User.id)
        .where(User.id == id, student_account())
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "学员不存在", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    # 从未发放课时的账号没有余额行，按三项均为零返回。
    return StudentDetail(
        id=row.id, username=row.username, display_name=row.display_name, created_at=row.created_at,
        lesson_credits=LessonCreditSummary(
            available=row.available or 0, frozen=row.frozen or 0, consumed=row.consumed or 0,
        ),
    )
