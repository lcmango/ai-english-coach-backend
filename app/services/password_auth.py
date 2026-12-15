from collections.abc import Callable
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auth import AdminSession, LoginIdentity, LoginSession, PasswordRateLimit, User
from app.schemas.auth import ContactInput, ContactOutput, CurrentUser, PasswordChange, PasswordLogin, PhoneRequest, ProfilePatch, Register
from app.services.auth import AuthError, create_session, lock, now_utc, session_user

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
    # 使用数据库唯一约束处理并发注册和登录标识更新。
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


def lock_account_for_update(db: Session, user_id: UUID, token: str | None) -> User:
    user = db.get(User, user_id, with_for_update=True, populate_existing=True)
    # 拿到账号锁后重新验会话，避免排队中的请求使用刚被撤销的会话。
    if user is None or session_user(db, token) != user_id:
        raise AuthError(401, "请先登录")
    return user


def update_profile(db: Session, user_id: UUID, token: str | None, payload: ProfilePatch) -> CurrentUser:
    user = lock_account_for_update(db, user_id, token)
    if payload.contact is not None:
        apply_contact(db, user, payload.contact)
    if payload.username is not None:
        user.username = payload.username
    # 两个字段一起提交，任一登录标识冲突都回滚整次资料更新。
    write_account(db, db.commit)
    return account(db, user_id)


def change_password(
    db: Session, user_id: UUID, token: str | None, payload: PasswordChange, source: str,
) -> None:
    throttle(db, "change-password", source, 20, str(user_id))
    user = lock_account_for_update(db, user_id, token)
    if user.password_hash is None:
        raise AuthError(409, "当前账号尚未设置密码")
    current_password = payload.current_password.get_secret_value()
    new_password = payload.new_password.get_secret_value()
    try:
        hasher.verify(user.password_hash, current_password)
    except VerifyMismatchError:
        raise AuthError(400, "当前密码错误") from None
    if current_password == new_password:
        raise AuthError(400, "新密码不能与当前密码相同")
    user.password_hash = hasher.hash(new_password)
    # 密码与会话在同一事务中更新，避免只完成其中一步。
    db.execute(delete(LoginSession).where(LoginSession.user_id == user_id))
    db.execute(delete(AdminSession).where(AdminSession.user_id == user_id))
    db.commit()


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


def verify_credentials(db: Session, payload: PasswordLogin, source: str) -> User:
    identifier = payload.identifier
    contact_identifier = identifier.strip()
    if "@" in contact_identifier:
        account_key = contact_identifier.lower()
        statement = select(User).where(User.email == account_key)
        user = db.scalar(statement)
    else:
        # 纯数字也可以是旧用户名。若两种标识恰好都存在，优先匹配相同的用户名。
        try:
            phone = PhoneRequest(phone=contact_identifier).phone
        except ValueError:
            phone = None
        # 只有联系方式需要规范化，用户名按原始输入精确查询。
        statement = select(User).where(User.username == identifier)
        user = db.scalar(statement)
        if user is None and phone:
            statement = select(User).where(User.phone == phone)
            user = db.scalar(statement)
        account_key = phone or identifier
    throttle(db, "login", source, 40, str(user.id) if user else account_key)
    if user is not None:
        # 与改密使用同一把账号锁，按最新密码校验后才能创建会话。
        user = db.scalar(
            statement.where(User.id == user.id).with_for_update().execution_options(populate_existing=True)
        )
    password = payload.password.get_secret_value()
    try:
        hasher.verify(user.password_hash if user and user.password_hash else dummy_hash, password)
    except VerifyMismatchError:
        raise AuthError(401, "登录标识或密码错误") from None
    if not user or not user.password_hash:
        raise AuthError(401, "登录标识或密码错误")
    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(password)
    return user


def login(db: Session, payload: PasswordLogin, source: str) -> tuple[UUID, str]:
    user = verify_credentials(db, payload, source)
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
