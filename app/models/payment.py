"""课时包与支付记录。商品可编辑，支付单保留成交时的商品快照。"""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("user_id", "request_key", name="uq_payment_request"),
        CheckConstraint("amount > 0", name="ck_payment_amount"),
        CheckConstraint("channel IN ('wechat','alipay')", name="ck_payment_channel"),
        CheckConstraint("status IN ('pending','closed','paid','refunding','refunded')", name="ck_payment_status"),
        {"comment": "网关支付记录，每次切换渠道生成新记录，不存密钥或支付链接"},
    )

    out_trade_no: Mapped[str] = mapped_column(String(64), primary_key=True, comment="本站生成的支付单号")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True, comment="付款账号")
    request_key: Mapped[UUID] = mapped_column(comment="同一账号同一次请求的重试凭据")
    purchase_id: Mapped[UUID] = mapped_column(comment="同一账号一次购买的各渠道尝试共用此编号")
    product_id: Mapped[str] = mapped_column(String(64), comment="服务端商品标识")
    tutor_id: Mapped[UUID | None] = mapped_column(ForeignKey("tutors.id"), comment="成交老师，旧订单可为空")
    quantity: Mapped[int | None] = mapped_column(comment="下单时课时数快照，旧订单可为空")
    subject: Mapped[str] = mapped_column(String(128), comment="下单时的商品名快照")
    amount: Mapped[int] = mapped_column(comment="下单时的应付金额，单位分")
    channel: Mapped[str] = mapped_column(String(10), comment="微信或支付宝")
    status: Mapped[str] = mapped_column(String(16), comment="本地确认的支付或退款状态")
    order_no: Mapped[str | None] = mapped_column(String(128), unique=True, comment="网关订单号")
    trade_no: Mapped[str | None] = mapped_column(String(128), comment="渠道交易流水号")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="本地下单时间")
    expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="网关支付过期时间")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="网关确认到账时间，退款后保留")
    refund_by: Mapped[str | None] = mapped_column(String(64), comment="发起退款的管理员 ID 或 duplicate")
    refund_reason: Mapped[str | None] = mapped_column(String(26), comment="首次退款原因，重试沿用")
    refund_next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, comment="待确认退款的下次重试时间")


class LessonPackage(Base):
    __tablename__ = "lesson_packages"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND amount > 0", name="ck_lesson_package_positive"),
        {"comment": "老师独立定价的正式课时包，下架保留历史订单"},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4, comment="课时包商品 ID")
    tutor_id: Mapped[UUID] = mapped_column(ForeignKey("tutors.id"), index=True, comment="归属老师，创建后不可更换")
    subject: Mapped[str] = mapped_column(String(64), comment="支付页面商品名称")
    quantity: Mapped[int] = mapped_column(comment="购买一次发放的课时数")
    amount: Mapped[int] = mapped_column(comment="整包售价，人民币分")
    is_active: Mapped[bool] = mapped_column(default=False, comment="上架后且老师公开时可购买")


class PurchasedCredit(Base):
    __tablename__ = "purchased_credits"
    __table_args__ = (
        CheckConstraint("available >= 0 AND frozen >= 0 AND consumed >= 0", name="ck_purchased_nonnegative"),
        {"comment": "已发放的付费课时明细，属于学员总账户的一部分，按原支付单追踪退款"},
    )

    number: Mapped[str] = mapped_column(ForeignKey("payments.out_trade_no"), primary_key=True, comment="实际发课的支付单")
    user_id: Mapped[UUID] = mapped_column(ForeignKey("lesson_credits.user_id"), index=True, comment="学员账号")
    tutor_id: Mapped[UUID] = mapped_column(ForeignKey("tutors.id"), comment="仅限该老师")
    available: Mapped[int] = mapped_column(comment="未预约且未申请退款的课时")
    frozen: Mapped[int] = mapped_column(default=0, comment="已预约待结算")
    consumed: Mapped[int] = mapped_column(default=0, comment="已消耗")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="到账发放时间")
