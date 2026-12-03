from collections.abc import Callable
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auth import LoginIdentity, PasswordRateLimit, User
from app.schemas.auth import ContactInput, ContactOutput, CurrentUser, PasswordLogin, PhoneRequest, Register
from app.services.auth import AuthError, create_session, lock, now_utc

hasher = PasswordHasher()
# 不存在的用户名也做一次哈希校验，减小从响应时间判断账号是否存在的差异。
dummy_hash = hasher.hash(token_urlsafe(32))


def throttle(db: Session, action: str, source: str, limit: int, account_key: str | None = None) -> None:
    # 先提交计数再校验密码。固定锁顺序，多个 API 进程共用同一限流记录。
    limits = [(f"{action}:source:{source}", limit)]
    if account_key is not None:
        limits.append((f"{action}:account:{account_key}", 8))
    now = now_utc()
    for label, maximum in limits:
        key = sha256(label.encode()).hexdigest()
        lock(db, "password-rate:" + key)
        row = db.get(PasswordRateLimit, key)
        if row is None:
            db.add(PasswordRateLimit(key=key, window_started_at=now, attempts=1))
        elif row.window_started_at <= now - timedelta(minutes=15):
            row.window_started_at, row.attempts = now, 1
        elif row.attempts >= maximum:
            raise AuthError(429, "请求过于频繁，请稍后再试")
        else:
            row.attempts += 1
    db.commit()



def write_account(db: Session, write: Callable[[], None]) -> None:
    # 唯一约束处理并发注册或修改联系方式，避免两个账号共享同一登录标识。
    try:
        write()
    except IntegrityError as error:
        db.rollback()
        if getattr(error.orig, "sqlstate", None) == "23505":
            raise AuthError(409, "用户名或联系方式已被使用") from None
        raise


def apply_contact(db: Session, user: User, contact: ContactInput) -> ContactOutput:
    # 手机旧身份仍可登录短信。新账号不能占用已由其他学员验证的手机号。
    if contact.kind == "phone":
        lock(db, "sms-phone:" + contact.value)
        claimed = db.scalar(select(LoginIdentity.user_id).where(
            LoginIdentity.kind == "phone", LoginIdentity.identifier == contact.value,
        ))
        legacy_username = None
        if contact.value.startswith("+86"):
            legacy_username = db.scalar(select(User.id).where(User.username == contact.value[3:]))
        if any(owner is not None and owner != user.id for owner in (claimed, legacy_username)):
            raise AuthError(409, "用户名或联系方式已被使用")
    old = (user.phone, user.email)
    user.phone = contact.value if contact.kind == "phone" else None
    user.email = contact.value if contact.kind == "email" else None
    if old != (user.phone, user.email):
        user.contact_verified_at = None
    return ContactOutput(kind=contact.kind, value=contact.value, verified=user.contact_verified_at is not None)


def save_contact(db: Session, user_id: UUID, contact: ContactInput) -> ContactOutput:
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise AuthError(401, "请先登录")
    result = apply_contact(db, user, contact)
    write_account(db, db.commit)
    return result


def register(db: Session, payload: Register, source: str) -> tuple[UUID, str]:
    throttle(db, "register", source, 10)
    user_id = uuid4()
    now = now_utc()
    user = User(id=user_id, username=payload.username, created_at=now,
                password_hash=hasher.hash(payload.password.get_secret_value()))
    apply_contact(db, user, payload.contact)
    db.add(user)
    # 先写学员行，确保会话的外键已经有对应记录。
    write_account(db, db.flush)
    token = create_session(db, user_id, now)
    db.commit()
    return user_id, token


def login(db: Session, payload: PasswordLogin, source: str) -> tuple[UUID, str]:
    value = payload.identifier.strip().lower()
    if "@" in value:
        statement = select(User).where(User.email == value)
        user = db.scalar(statement)
    else:
        # 纯数字也可以是旧用户名。若两种标识恰好都存在，优先匹配相同的用户名。
        try:
            phone = PhoneRequest(phone=value).phone
        except ValueError:
            phone = None
        user = db.scalar(select(User).where(User.username == value))
        if user is None and phone:
            user = db.scalar(select(User).where(User.phone == phone))
        value = phone or value
    throttle(db, "login", source, 40, str(user.id) if user else value)
    password = payload.password.get_secret_value()
    try:
        hasher.verify(user.password_hash if user and user.password_hash else dummy_hash, password)
    except VerifyMismatchError:
        raise AuthError(401, "登录标识或密码错误") from None
    if not user or not user.password_hash:
        raise AuthError(401, "登录标识或密码错误")
    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(password)
    token = create_session(db, user.id, now_utc())
    db.commit()
    return user.id, token


def account(db: Session, user_id: UUID) -> CurrentUser:
    user = db.get(User, user_id)
    if user is None:
        raise AuthError(401, "请先登录")
    kind = "phone" if user.phone else "email"
    value = user.phone or user.email
    contact = ContactOutput(kind=kind, value=value, verified=user.contact_verified_at is not None) if value else None
    return CurrentUser(id=user.id, username=user.username, phone=user.phone, email=user.email, contact=contact)
