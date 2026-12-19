"""学员接口使用登录 Cookie，退款使用独立后台会话，网关回调仅接受签名认证。"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import select

from app.models.payment import Payment
from app.routers.admin_auth import ADMIN_PATH, CurrentAdmin
from app.routers.auth import Config, Database, Token, check_origin, require_user
from app.schemas.payment import AdminPayment, Checkout, CreatePayment, PaymentView, RefundRequest
from app.services import pay_gateway, payment


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["支付"], dependencies=[Depends(no_store)])
ORDERS = "/api/v1/pay/orders"


@router.post(ORDERS, response_model_exclude_none=True, summary="创建或重试课时包支付")
def create_order(
    payload: CreatePayment, request: Request, db: Database, settings: Config,
    key: Annotated[UUID, Header(alias="Idempotency-Key")], token: Token = None,
) -> Checkout:
    check_origin(request)
    return payment.checkout(db, settings, require_user(db, token), key, payload)


@router.get(ORDERS, summary="我的支付记录，按创建时间倒序")
def my_orders(
    db: Database, token: Token = None, purchase_id: UUID | None = None,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[PaymentView]:
    query = select(Payment).where(Payment.user_id == require_user(db, token))
    if purchase_id:
        query = query.where(Payment.purchase_id == purchase_id)
    rows = db.scalars(query.order_by(Payment.created_at.desc(), Payment.out_trade_no).offset(offset).limit(limit))
    return [PaymentView.model_validate(row) for row in rows]


@router.get(ORDERS + "/{out_trade_no}", summary="查单并同步到账结果")
def query_order(out_trade_no: str, db: Database, settings: Config, token: Token = None) -> PaymentView:
    row = payment.get_payment(db, out_trade_no, require_user(db, token))
    if row.status in ("pending", "closed", "refunding"):
        # 身份与归属已核验。外部请求期间释放连接，避免频繁轮询占满连接池。
        db.commit()
        result = pay_gateway.order(settings, out_trade_no)
        row = payment.reconcile(db, out_trade_no, result)
    return PaymentView.model_validate(row)


async def raw_body(request: Request) -> bytes:
    # 仅异步读取原文，签名校验和同步数据库操作在 FastAPI 工作线程执行。
    return await request.body()


@router.post("/api/v1/pay/notify", status_code=204, summary="网关到账通知（仅服务端）")
def notify(
    request: Request, db: Database, settings: Config, body: Annotated[bytes, Depends(raw_body)],
) -> Response:
    notice = pay_gateway.verify_notice(
        settings, request.headers.get("X-Pay-Timestamp", ""), request.headers.get("X-Pay-Signature", ""), body,
    )
    payment.reconcile(db, notice.out_trade_no, notice)
    return Response(status_code=204)


@router.post(ADMIN_PATH + "/pay/orders/{out_trade_no}/refund", summary="管理员发起或确认全额退款")
def refund_order(
    out_trade_no: str, payload: RefundRequest, request: Request, db: Database, settings: Config, admin: CurrentAdmin,
) -> PaymentView:
    check_origin(request)
    return PaymentView.model_validate(payment.refund_payment(db, settings, out_trade_no, admin.id, payload.reason))

@router.get(ADMIN_PATH + "/pay/orders", summary="后台按学员或支付单号查询支付记录")
def admin_orders(
    db: Database, admin: CurrentAdmin, user_id: UUID | None = None, out_trade_no: str | None = None,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[AdminPayment]:
    query = select(Payment)
    if user_id:
        query = query.where(Payment.user_id == user_id)
    if out_trade_no:
        query = query.where(Payment.out_trade_no == out_trade_no)
    rows = db.scalars(query.order_by(Payment.created_at.desc(), Payment.out_trade_no).offset(offset).limit(limit))
    return [AdminPayment.model_validate(row) for row in rows]
