from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest, digest
from secrets import randbelow, token_urlsafe
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.auth import LoginIdentity, LoginSession, User, VerificationCode

CODE_TTL = 300
RESEND_DELAY = 60
SESSION_TTL = 7 * 24 * 60 * 60
MAX_ATTEMPTS = 5


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        self.status = status
        self.detail = detail


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def lock(db: Session, key: str) -> None:
    # 同一手机号的发码、校验及首次注册串行执行，锁随事务自动释放。
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def latest_code(db: Session, phone: str) -> VerificationCode | None:
    statement = select(VerificationCode).where(VerificationCode.phone == phone)
    return db.scalar(statement.order_by(VerificationCode.created_at.desc()).limit(1))


def code_digest(secret: str, code_id: UUID, phone: str, code: str) -> str:
    return digest(secret.encode(), f"{code_id}:{phone}:{code}".encode(), "sha256").hex()


def session_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def issue_code(db: Session, phone: str, source: str, secret: str, deliver) -> str:
    # 固定锁顺序：先来源后手机号。验证码校验只锁手机号。
    lock(db, "sms-source:" + source)
    lock(db, "sms-phone:" + phone)
    now = now_utc()
    latest = latest_code(db, phone)
    if latest and latest.created_at > now - timedelta(seconds=RESEND_DELAY):
        raise AuthError(429, "请稍后再获取验证码")

    since = now - timedelta(hours=1)
    for column, value, limit in (
        (VerificationCode.phone, phone, 5),
        (VerificationCode.source, source, 20),
    ):
        count = db.scalar(select(func.count()).select_from(VerificationCode).where(
            column == value, VerificationCode.created_at > since
        ))
        if count >= limit:
            raise AuthError(429, "验证码请求过于频繁")

    code_id = uuid4()
    code = f"{randbelow(1_000_000):06d}"
    db.add(VerificationCode(
        id=code_id, phone=phone, source=source, digest=code_digest(secret, code_id, phone, code),
        created_at=now, expires_at=now + timedelta(seconds=CODE_TTL),
    ))
    db.flush()
    result = deliver(phone, code)
    db.commit()
    return result


def login(db: Session, phone: str, code: str, secret: str) -> tuple[UUID, str]:
    lock(db, "sms-phone:" + phone)
    now = now_utc()
    challenge = latest_code(db, phone)
    invalid = AuthError(400, "验证码无效或已过期")
    if (not challenge or challenge.consumed_at is not None or challenge.expires_at <= now
            or challenge.attempts >= MAX_ATTEMPTS):
        raise invalid
    expected = code_digest(secret, challenge.id, phone, code)
    if not compare_digest(challenge.digest, expected):
        challenge.attempts += 1
        db.commit()  # 错误次数必须保存，否则事务回滚后可以无限重试。
        raise invalid

    challenge.consumed_at = now
    identity = db.scalar(select(LoginIdentity).where(
        LoginIdentity.kind == "phone", LoginIdentity.identifier == phone,
    ))
    if identity is None:
        user_id = uuid4()
        # 旧短信入口不能把持有未验证联系方式的密码账号自动绑定给他人。
        if db.scalar(select(User.id).where(User.phone == phone)):
            raise AuthError(409, "手机号已被使用")
        db.add(User(id=user_id, created_at=now, phone=phone, contact_verified_at=now))
        db.flush()
        db.add(LoginIdentity(user_id=user_id, kind="phone", identifier=phone, verified_at=now))
    else:
        user_id = identity.user_id

    token = create_session(db, user_id, now)
    db.commit()
    return user_id, token


def create_session(db: Session, user_id: UUID, now: datetime) -> str:
    # 两种登录方式复用会话生成规则，调用方在账号和会话都就绪后提交。
    token = token_urlsafe(32)
    db.add(LoginSession(digest=session_digest(token), user_id=user_id,
                        expires_at=now + timedelta(seconds=SESSION_TTL)))
    return token


def session_user(db: Session, token: str | None) -> UUID:
    if token:
        session = db.get(LoginSession, session_digest(token), populate_existing=True)
        if session and session.expires_at > now_utc():
            return session.user_id
    raise AuthError(401, "请先登录")


def logout(db: Session, token: str | None) -> None:
    if token:
        session = db.get(LoginSession, session_digest(token))
        if session:
            db.delete(session)
            db.commit()
