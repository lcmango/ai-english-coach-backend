from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"comment": "用户账号及联系方式"}

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="学员账号 ID")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="账号创建时间")

    # 首版每位学员只有一套密码和一个联系方式。旧短信账号可以暂时没有密码。
    username: Mapped[str | None] = mapped_column(String(32), unique=True, comment="登录用户名，旧短信账号可为空")
    display_name: Mapped[str | None] = mapped_column(String(100), comment="学员显示名，供授课老师查看")
    password_hash: Mapped[str | None] = mapped_column(String(255), comment="登录密码的哈希值")
    email: Mapped[str | None] = mapped_column(String(254), unique=True, comment="学员联系邮箱")
    phone: Mapped[str | None] = mapped_column(String(16), unique=True, comment="学员联系手机号")
    contact_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="当前联系方式完成验证的时间，未验证时为空",
    )


class LoginIdentity(Base):
    # 账号 ID 独立于手机号，将来可为同一个学员绑定邮箱身份。
    __tablename__ = "login_identities"
    __table_args__ = (
        UniqueConstraint("kind", "identifier", name="uq_login_identity"),
        {"comment": "已验证的登录标识及其关联的学员账号"},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4, comment="登录标识记录 ID")
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="关联的学员账号 ID",
    )
    kind: Mapped[str] = mapped_column(String(16), comment="登录标识类型，目前使用 phone")
    identifier: Mapped[str] = mapped_column(String(254), comment="登录标识的值，目前为手机号")
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="登录标识完成验证的时间")


class VerificationCode(Base):
    __tablename__ = "verification_codes"
    __table_args__ = (
        Index("ix_code_phone_created", "phone", "created_at"),
        Index("ix_code_source_created", "source", "created_at"),
        {"comment": "短信验证码的发放和校验记录"},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, comment="验证码记录 ID")
    phone: Mapped[str] = mapped_column(String(16), comment="接收验证码的手机号")
    source: Mapped[str] = mapped_column(String(45), comment="发码请求的客户端 IP，用于限流")
    digest: Mapped[str] = mapped_column(String(64), comment="验证码摘要")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="验证码发放时间")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="验证码失效时间")
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="验证码成功使用的时间，未使用时为空")
    attempts: Mapped[int] = mapped_column(default=0, comment="验证码校验失败次数")


class LoginSession(Base):
    # Cookie 保存随机令牌，数据库只保存摘要，退出时删除对应会话。
    __tablename__ = "login_sessions"
    __table_args__ = {"comment": "学员登录会话"}

    digest: Mapped[str] = mapped_column(String(64), primary_key=True, comment="会话 Cookie 中随机令牌的摘要")
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="关联的学员账号 ID",
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, comment="会话失效时间")


class PasswordRateLimit(Base):
    __tablename__ = "password_rate_limits"
    __table_args__ = {"comment": "注册和密码登录的请求限流记录"}

    key: Mapped[str] = mapped_column(String(64), primary_key=True, comment="按操作和来源或账号生成的限流键摘要")
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="当前限流窗口的开始时间")
    attempts: Mapped[int] = mapped_column(comment="当前窗口内计入限流的请求次数")


class AdminMembership(Base):
    """后台角色单独授予，官网的注册和资料接口不写入此表。"""

    __tablename__ = "admin_memberships"
    __table_args__ = {"comment": "运营后台角色分配，每个用户最多一条；未分配时无后台权限"}

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, comment="被授予后台角色的用户账号 ID",
    )
    role: Mapped[str] = mapped_column(String(32), comment="后台角色代码，目前支持 admin")


class AdminSession(Base):
    """后台令牌使用独立表。撤销成员资格时数据库同时删除对应会话。"""

    __tablename__ = "admin_sessions"
    __table_args__ = {"comment": "独立于官网的运营后台登录会话；撤销后台角色时级联清除"}

    digest: Mapped[str] = mapped_column(String(64), primary_key=True, comment="后台 Cookie 令牌的摘要")
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin_memberships.user_id", ondelete="CASCADE"), index=True, comment="会话所属的后台成员账号 ID",
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, comment="后台会话失效时间")
