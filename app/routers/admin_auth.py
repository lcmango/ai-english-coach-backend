from datetime import timedelta
from secrets import token_urlsafe
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, select

from app.models.auth import AdminMembership, AdminSession, User
from app.routers.auth import Config, Database, check_origin
from app.schemas.auth import PasswordLogin
from app.services.auth import AuthError, now_utc, session_digest
from app.services.password_auth import verify_credentials

ADMIN_PATH = "/api/v1/admin"
COOKIE = "peiyu_admin_session"
SESSION_TTL = 8 * 60 * 60
ADMIN_ROLE = "admin"
Token = Annotated[str | None, Cookie(alias=COOKIE, max_length=128)]
router = APIRouter(prefix=f"{ADMIN_PATH}/auth", tags=["运营后台认证"])


class AdminAccount(BaseModel):
    id: UUID
    username: str | None
    role: str


def require_admin(db: Database, token: Token = None) -> AdminAccount:
    # 每次请求查当前角色。官网 Cookie 使用不同名称和会话表，不授予后台访问权。
    if token:
        account = db.execute(
            select(User.id, User.username, AdminMembership.role)
            .join(AdminMembership, AdminMembership.user_id == User.id)
            .join(AdminSession, AdminSession.user_id == AdminMembership.user_id)
            .where(
                AdminSession.digest == session_digest(token),
                AdminSession.expires_at > now_utc(),
                AdminMembership.role == ADMIN_ROLE,
            )
        ).one_or_none()
        if account is not None:
            return AdminAccount(id=account.id, username=account.username, role=account.role)
    raise HTTPException(401, "请登录运营后台", headers={"Cache-Control": "no-store"})


CurrentAdmin = Annotated[AdminAccount, Depends(require_admin)]


@router.post("/login")
def login(payload: PasswordLogin, request: Request, response: Response, settings: Config, db: Database) -> AdminAccount:
    check_origin(request)
    try:
        user = verify_credentials(db, payload, request.client.host if request.client else "")
    except AuthError as error:
        raise HTTPException(error.status, error.detail, headers={"Cache-Control": "no-store"}) from error
    # 密码校验持有账号行锁，授予和撤销权限也取同一把锁，避免与会话签发交错。
    membership = db.get(AdminMembership, user.id)
    if membership is None or membership.role != ADMIN_ROLE:
        raise HTTPException(403, "当前账号没有后台权限", headers={"Cache-Control": "no-store"})

    now = now_utc()
    token = token_urlsafe(32)
    db.execute(delete(AdminSession).where(AdminSession.user_id == user.id, AdminSession.expires_at <= now))
    db.add(AdminSession(digest=session_digest(token), user_id=user.id, expires_at=now + timedelta(seconds=SESSION_TTL)))
    account = AdminAccount(id=user.id, username=user.username, role=membership.role)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        COOKIE, token, max_age=SESSION_TTL, path=ADMIN_PATH, httponly=True,
        secure=settings.auth_cookie_secure, samesite="strict",
    )
    return account


@router.get("/me")
def me(response: Response, account: CurrentAdmin) -> AdminAccount:
    response.headers["Cache-Control"] = "no-store"
    return account


@router.post("/logout", status_code=204)
def logout(request: Request, settings: Config, db: Database, token: Token = None) -> Response:
    check_origin(request)
    if token:
        db.execute(delete(AdminSession).where(AdminSession.digest == session_digest(token)))
        db.commit()
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        COOKIE, path=ADMIN_PATH, httponly=True, secure=settings.auth_cookie_secure, samesite="strict",
    )
    return response
