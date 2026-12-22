from functools import partial
from ipaddress import ip_address
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.models.tutor import Tutor, TutorApplication
from app.schemas.auth import (
    CodeLogin, CodeSent, ContactInput, ContactOutput, CurrentUser, PasswordChange, PasswordLogin,
    PhoneRequest, ProfilePatch, Register, SessionUser,
)
from app.services import auth, password_auth
from app.services.sms import deliver_code

router = APIRouter(prefix="/api/v1/auth", tags=["学员认证"])
COOKIE = "peiyu_session"
Database = Annotated[Session, Depends(get_db)]
Config = Annotated[Settings, Depends(get_settings)]
Token = Annotated[str | None, Cookie(alias=COOKIE, max_length=128)]


def code_secret(settings: Settings) -> str:
    secret = settings.auth_code_secret
    if secret is None or len(secret.get_secret_value().encode()) < 32:
        raise HTTPException(503, "验证码认证尚未配置")
    return secret.get_secret_value()


def check_origin(request: Request) -> None:
    # Cookie 接口默认同源。官网可通过同源代理访问，命令行不发送 Origin。
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "不允许跨来源提交")


# 预留短信服务接入；目前仅允许明确开启的本机开发发码。
@router.post("/code", response_model_exclude_none=True)
def send_code(payload: PhoneRequest, request: Request, response: Response,
              settings: Config, db: Database) -> CodeSent:
    check_origin(request)
    source = request.client.host if request.client else ""
    try:
        local = ip_address(source).is_loopback
    except ValueError:
        local = False
    # 当前仅提供回环地址上的开发联调。生产默认关闭，不会返回验证码。
    if not settings.auth_dev_mode or not local:
        raise HTTPException(503, "短信服务尚未接入")
    secret = code_secret(settings)
    try:
        delivered = auth.issue_code(db, payload.phone, source, secret, partial(deliver_code, settings))
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error
    response.headers["Cache-Control"] = "no-store"
    return CodeSent(expires_in=auth.CODE_TTL, resend_after=auth.RESEND_DELAY, dev_code=delivered)


# 保留原短信登录路径。新的网站登录调用 /password/login。
@router.post("/login", response_model_exclude_none=True)
def login(payload: CodeLogin, request: Request, response: Response, settings: Config,
          db: Database) -> CurrentUser:
    check_origin(request)
    try:
        user_id, token = auth.login(db, payload.phone, payload.code, code_secret(settings))
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error
    set_session_cookie(response, settings, token)
    return CurrentUser(id=user_id, phone=payload.phone)


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=auth.SESSION_TTL, httponly=True,
                        secure=settings.auth_cookie_secure, samesite="strict")
    response.headers["Cache-Control"] = "no-store"


def require_user(db: Session, token: str | None):
    try:
        return auth.session_user(db, token)
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error


@router.post("/register", status_code=201, response_model_exclude_none=True)
def register(payload: Register, request: Request, response: Response, settings: Config,
             db: Database) -> CurrentUser:
    check_origin(request)
    try:
        user_id, token = password_auth.register(db, payload, request.client.host if request.client else "")
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error
    set_session_cookie(response, settings, token)
    return password_auth.account(db, user_id)


@router.post("/password/login", response_model_exclude_none=True)
def password_login(payload: PasswordLogin, request: Request, response: Response,
                   settings: Config, db: Database) -> CurrentUser:
    check_origin(request)
    try:
        user_id, token = password_auth.login(db, payload, request.client.host if request.client else "")
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error
    set_session_cookie(response, settings, token)
    return password_auth.account(db, user_id)


@router.get("/me", response_model_exclude_unset=True)
def me(response: Response, db: Database, token: Token = None) -> SessionUser:
    response.headers["Cache-Control"] = "no-store"
    user_id = require_user(db, token)
    account = password_auth.account(db, user_id)
    # 同一条查询读取绑定和最新申请，避免审核提交时读到两个不同的状态。
    # 运营手工绑定的导师可能没有申请历史，权限始终以档案绑定为准。
    bound = select(Tutor.id).where(Tutor.user_id == user_id).exists()
    latest = (select(TutorApplication.status).where(TutorApplication.user_id == user_id)
              .order_by(TutorApplication.submitted_at.desc(), TutorApplication.id.desc()).limit(1))
    is_tutor, status = db.execute(select(bound, latest.scalar_subquery())).one()
    # 保持旧接口省略空联系方式的行为，未申请时显式返回 null。
    return SessionUser(**account.model_dump(exclude_none=True), is_tutor=is_tutor, tutor_application_status=status)


@router.put("/me/contact")
def update_contact(payload: ContactInput, request: Request, response: Response,
                   db: Database, token: Token = None) -> ContactOutput:
    check_origin(request)
    # 更新当前学员的联系信息，不能借此修改登录身份或将联系方式标为已验证。
    try:
        contact = password_auth.save_contact(db, require_user(db, token), payload)
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error
    response.headers["Cache-Control"] = "no-store"
    return contact


@router.patch("/me/profile", response_model_exclude_none=True)
def update_profile(payload: ProfilePatch, request: Request, response: Response,
                   db: Database, token: Token = None) -> CurrentUser:
    check_origin(request)
    user_id = require_user(db, token)
    try:
        account = password_auth.update_profile(db, user_id, token, payload)
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error
    response.headers["Cache-Control"] = "no-store"
    return account


@router.put("/me/password", status_code=204)
def update_password(payload: PasswordChange, request: Request, settings: Config,
                    db: Database, token: Token = None) -> Response:
    check_origin(request)
    user_id = require_user(db, token)
    try:
        password_auth.change_password(db, user_id, token, payload, request.client.host if request.client else "")
    except auth.AuthError as error:
        raise HTTPException(error.status, error.detail) from error
    return clear_session_cookie(settings)


@router.post("/logout", status_code=204)
def logout(request: Request, settings: Config, db: Database, token: Token = None) -> Response:
    check_origin(request)
    auth.logout(db, token)
    return clear_session_cookie(settings)


def clear_session_cookie(settings: Settings) -> Response:
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(COOKIE, httponly=True, secure=settings.auth_cookie_secure, samesite="strict")
    return response
