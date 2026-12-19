from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, model_validator

Channel = Literal["wechat", "alipay"]
Status = Literal["pending", "closed", "paid", "refunding", "refunded"]


class CreatePayment(BaseModel):
    # 禁止前端透传金额、订单归属、回跳地址等网关参数。
    model_config = ConfigDict(extra="forbid")
    product_id: UUID | None = Field(default=None, description="固定课时包 ID，与自由选课互斥")
    tutor_id: UUID | None = Field(default=None, description="自由选课的老师 ID")
    quantity: StrictInt | None = Field(default=None, ge=1, le=10000, description="自由选课的总节数")
    purchase_id: UUID = Field(description="一次购买共用，切换支付渠道时保持不变")
    channel: Channel

    @model_validator(mode="after")
    def check_selection(self):
        # 两种请求只允许选一种，避免把套餐总价误当成单节价，或用自选数量覆盖套餐权益。
        if self.product_id is not None:
            if self.tutor_id is not None or self.quantity is not None:
                raise ValueError("购买固定课时包时请勿传入老师或节数")
        elif self.tutor_id is None or self.quantity is None:
            raise ValueError("请选择课时包，或同时提供老师和购买节数")
        return self


class LessonQuote(BaseModel):
    tutor_id: UUID
    quantity: int
    unit_amount: int = Field(description="老师正式课单节原价，分")
    amount: int = Field(description="本次购买实际总价，分")
    matched_product_id: UUID | None = Field(description="实际采用的优惠包 ID，单价计费时为空")
    subject: str


class RefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(default="课时包全额退款", min_length=1, max_length=26)


class PaymentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    out_trade_no: str
    purchase_id: UUID
    product_id: str
    tutor_id: UUID | None
    quantity: int | None
    subject: str
    amount: int = Field(description="人民币分")
    channel: Channel
    status: Status
    created_at: datetime
    expire_at: datetime | None
    paid_at: datetime | None


class Checkout(PaymentView):
    code_url: str | None = None
    pay_url: str | None = None


class GatewayIdentity(BaseModel):
    # 只提取对账所需字段。拒绝把布尔值或小数字符串自动转换成分。
    out_trade_no: str = Field(pattern=r"^P[0-9a-f]{32}$")
    order_no: str = Field(min_length=1, max_length=128)
    amount: StrictInt
    channel: Channel


class PaidNotice(GatewayIdentity):
    event: Literal["order.paid"]
    paid_at: AwareDatetime
    trade_no: str = Field(min_length=1, max_length=128)


class GatewayOrder(GatewayIdentity):
    status: Status
    expire_at: AwareDatetime
    paid_at: AwareDatetime | None = None
    trade_no: str | None = Field(default=None, min_length=1, max_length=128)
    code_url: str | None = None
    pay_url: str | None = None


class PackageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    subject: str = Field(min_length=1, max_length=64, pattern=r"^[^/=&\x00-\x1f]+$")
    quantity: StrictInt = Field(ge=1, le=10000)
    amount: StrictInt = Field(ge=1, le=2_147_483_647, description="整包价格，分")
    is_active: bool = False


class PackageView(PackageInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    tutor_id: UUID


class AdminPayment(PaymentView):
    user_id: UUID
    order_no: str | None
    trade_no: str | None
    refund_reason: str | None
