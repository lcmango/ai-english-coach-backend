"""支付状态机。每次外部请求前先提交本地意图，收到响应后重新加锁读取最新状态。"""
import asyncio
import logging
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import get_engine
from app.models.lesson import LessonCreditEvent
from app.models.payment import LessonPackage, Payment, PurchasedCredit
from app.models.tutor import Tutor
from app.services.lesson import grant_credit, lock_credit
from app.schemas.payment import Checkout, CreatePayment, GatewayOrder, LessonQuote, PaidNotice
from app.services import pay_gateway
from app.services.auth import lock, now_utc

logger = logging.getLogger(__name__)


def get_payment(db: Session, number: str, user_id: UUID | None = None) -> Payment:
    payment = db.get(Payment, number)
    if not payment or (user_id is not None and payment.user_id != user_id):
        raise HTTPException(404, "支付单不存在")
    return payment


def purchase_lock(db: Session, user_id: UUID, purchase_id: UUID) -> None:
    # 不同渠道各有一行，仅锁支付行不能阻止两笔同时被认作首笔到账。
    lock(db, f"purchase:{user_id}:{purchase_id}")


def already_received(db: Session, user_id: UUID, purchase_id: UUID) -> bool:
    # 退款不会重新打开原购买。再次购买必须使用新的 purchase_id。
    return db.scalar(select(Payment.out_trade_no).where(
        Payment.user_id == user_id, Payment.purchase_id == purchase_id,
        Payment.paid_at.is_not(None),
    ).limit(1)) is not None


def quote_lessons(db: Session, tutor_id: UUID, quantity: int, *, for_checkout: bool = False) -> LessonQuote:
    """试算和正式下单共用同一套规则，所有金额均用整数分，绝不信任浏览器计算的价格。"""
    # 下单时共享锁保护价格和开关直到订单快照写入。没有任何套餐也能按原价购买。
    pricing = select(Tutor.unit_amount).where(
        Tutor.id == tutor_id, Tutor.is_published.is_(True), Tutor.purchase_enabled.is_(True),
    )
    unit_amount = db.scalar(pricing.with_for_update(read=True) if for_checkout else pricing)
    if unit_amount is None:
        raise HTTPException(404, "该老师暂未开放购课")
    total = unit_amount * quantity
    # 只比较同老师、同节数的在售套餐，不拆分拼单。同价时优先原价，优惠并列按 ID 选取。
    offers = select(LessonPackage).where(
        LessonPackage.tutor_id == tutor_id, LessonPackage.is_active.is_(True),
        LessonPackage.quantity == quantity,
    ).order_by(LessonPackage.amount, LessonPackage.id).limit(1)
    discount = db.scalar(offers.with_for_update(read=True) if for_checkout else offers)
    if discount and discount.amount >= total:
        discount = None
    amount = discount.amount if discount else total
    if amount > 2_147_483_647:
        raise HTTPException(422, "订单金额超出范围，请减少课时数量")
    return LessonQuote(
        tutor_id=tutor_id, quantity=quantity, unit_amount=unit_amount, amount=amount,
        matched_product_id=discount.id if discount else None,
        subject=discount.subject if discount else f"一对一正式课 · {quantity}节",
    )


def checkout(db: Session, settings: Settings, user_id: UUID, key: UUID, data: CreatePayment) -> Checkout:
    if not settings.pay_key or not settings.pay_notify_secret:
        raise HTTPException(503, "支付网关尚未配置")
    # 自选商品以老师标识，数量单独存入订单。匹配的优惠可能在网络重试前已经下架，
    # 因此不能用当下重新匹配出的套餐 ID 判断是否为同一次请求。
    product_id = str(data.product_id) if data.product_id else f"custom:{data.tutor_id}"
    lock(db, f"payment-request:{user_id}:{key}")
    purchase_lock(db, user_id, data.purchase_id)
    row = db.scalar(select(Payment).where(Payment.user_id == user_id, Payment.request_key == key))
    if row:
        if (
            (row.purchase_id, row.product_id, row.channel) != (data.purchase_id, product_id, data.channel)
            or (data.quantity is not None and data.quantity != row.quantity)
        ):
            raise HTTPException(409, "请勿对不同请求使用同一个幂等键")
        if row.status != "pending":
            return Checkout.model_validate(row)
    if already_received(db, user_id, data.purchase_id):
        raise HTTPException(409, "该次购买已到账，请刷新订单记录")
    if not row:
        # 仅首次创建支付单时读取在售商品。网络重试使用原单快照，防止调价影响已发出的订单。
        tutor_id, quantity = data.tutor_id, data.quantity
        if data.product_id:
            # 旧版套餐入口仅确定老师和节数，也要校验购课开关并自动取最低价。
            selected = db.scalar(select(LessonPackage).where(
                LessonPackage.id == data.product_id, LessonPackage.is_active.is_(True),
            ).with_for_update(read=True))
            if not selected:
                raise HTTPException(404, "课时包不存在或已下架")
            tutor_id, quantity = selected.tutor_id, selected.quantity
        package = quote_lessons(db, tutor_id, quantity, for_checkout=True)
        previous = db.scalar(select(Payment).where(
            Payment.user_id == user_id, Payment.purchase_id == data.purchase_id,
        ).limit(1))
        # 切换渠道时旧二维码仍有效。两张单必须对应同一商品和同一份权益。
        if previous and (
            previous.product_id, previous.amount, previous.quantity, previous.tutor_id, previous.subject
        ) != (product_id, package.amount, package.quantity, package.tutor_id, package.subject):
            raise HTTPException(409, "商品已变更，请重新确认购买")
        row = Payment(
            out_trade_no="P" + uuid4().hex, user_id=user_id, request_key=key,
            purchase_id=data.purchase_id, product_id=product_id, channel=data.channel,
            subject=package.subject, amount=package.amount, status="pending",
            quantity=package.quantity, tutor_id=package.tutor_id,
        )
        db.add(row)
    payload = {name: getattr(row, name) for name in ("out_trade_no", "subject", "channel", "amount")}
    # 即使下单超时，回调也能找到本地单，客户端原键重试会复用同一网关订单。
    db.commit()
    result = pay_gateway.order(settings, row.out_trade_no, payload)
    row = reconcile(db, row.out_trade_no, result)
    view = Checkout.model_validate(row)
    if row.status == "pending":
        # 请求网关期间，另一个渠道可能已经到账。不要再把仍有效的旧链接交给前端。
        if already_received(db, user_id, data.purchase_id):
            raise HTTPException(409, "该次购买已到账，请刷新订单记录")
        if row.channel == "wechat":
            view.code_url = result.code_url
        else:
            view.pay_url = result.pay_url
    return view


def reconcile(db: Session, number: str, result: GatewayOrder | PaidNotice) -> Payment:
    """查单、下单响应和签名通知共用此入口。调用方只能在事务提交后确认到账。"""
    row = get_payment(db, number)
    purchase_lock(db, row.user_id, row.purchase_id)
    # 获取锁前的 ORM 对象可能早已过时，尤其是等待网关响应时先收到了回调。
    db.refresh(row, with_for_update=True)
    if (
        (number, row.amount, row.channel) != (result.out_trade_no, result.amount, result.channel)
        or (row.order_no and row.order_no != result.order_no)
        or (row.trade_no and result.trade_no and row.trade_no != result.trade_no)
    ):
        raise HTTPException(409, "支付信息与本地订单不匹配")
    row.order_no = result.order_no
    if isinstance(result, GatewayOrder):
        row.expire_at = result.expire_at
        status = result.status
    else:
        status = "paid"

    # closed 仍可能迟到款。旧 pending/closed 响应和重放的到账通知都不能覆盖退款。
    if status == "paid" and row.status in ("pending", "closed"):
        duplicate = already_received(db, row.user_id, row.purchase_id)
        row.paid_at, row.trade_no = result.paid_at, result.trade_no
        row.status = "paid"
        if duplicate:
            # 将退款任务与到账记录一起持久化。通知只做本地事务，避免等待退款超过 10 秒。
            queue_refund(row, "duplicate", "同一购买重复付款")
        else:
            on_first_payment(db, row)
    elif status == "closed" and row.status == "pending":
        row.status = "closed"
    elif status in ("refunding", "refunded") and row.status != "refunded":
        if row.status == "paid":
            # 仅有本地已登记的退款可以改变已发课订单，避免迟到查询绕过课时回收。
            raise HTTPException(409, "支付与退款状态不一致，请人工核查")
        row.status = status
        row.paid_at = row.paid_at or result.paid_at
        row.trade_no = row.trade_no or result.trade_no
        if status == "refunded":
            row.refund_next_at = None
    db.commit()
    return row


def on_first_payment(db: Session, row: Payment) -> None:
    """到账、总余额、课时流水和老师专属批次一起提交，任一步失败均可安全重放。"""
    if not row.tutor_id or not row.quantity:
        # 历史无权益快照的订单不能按当前商品价格补发，也不能凭空生成通用课时。
        return
    grant_credit(db, row.user_id, row.quantity, f"payment:{row.out_trade_no}", "payment", row.subject)
    db.add(PurchasedCredit(
        number=row.out_trade_no, user_id=row.user_id, tutor_id=row.tutor_id, available=row.quantity,
    ))


def adjust_refund_credit(db: Session, row: Payment, restore: bool = False) -> None:
    """发起退款前收回整批可用课时。仅渠道明确拒绝时恢复，超时不能当作失败。"""
    credit = lock_credit(db, row.user_id)
    batch = db.get(PurchasedCredit, row.out_trade_no, with_for_update=True)
    if not batch:
        # 重复支付和历史无课时订单从未发课，无需扣减其他订单余额。
        if row.quantity and row.refund_by != "duplicate":
            raise HTTPException(409, "缺少原支付单的课时明细，请人工核查")
        return
    if not credit or not row.quantity or batch.user_id != row.user_id or batch.tutor_id != row.tutor_id:
        raise HTTPException(409, "课时账户不匹配")
    if batch.frozen or batch.consumed or batch.available != (0 if restore else row.quantity):
        raise HTTPException(409, "仅未预约且未使用的完整课时包可退款")
    delta = row.quantity if restore else -row.quantity
    batch.available += delta
    credit.available += delta
    phase = "restore" if restore else "refund"
    # 明确拒绝后管理员可再次发起退款，每次操作都保留独立流水。
    db.add(LessonCreditEvent(
        user_id=row.user_id, phase=phase, reference=f"{phase}:{row.out_trade_no}:{uuid4().hex}",
        actor=row.refund_by, reason=row.refund_reason, available_delta=delta, frozen_delta=0, consumed_delta=0,
    ))


def queue_refund(row: Payment, actor: str, reason: str) -> None:
    row.status = "refunding"
    row.refund_by = actor
    row.refund_reason = reason
    row.refund_next_at = now_utc()


def refund_payment(db: Session, settings: Settings, number: str, admin: UUID | None = None,
                   reason: str = "") -> Payment:
    row = get_payment(db, number)
    db.refresh(row, with_for_update=True)
    if row.status == "refunded":
        return row
    # 扫描结果可能已被另一进程领取。锁内复核任务到期时间，避免重复提交在途请求。
    if admin is None and db.scalar(select(Payment.out_trade_no).where(
        Payment.out_trade_no == number, Payment.refund_next_at <= now_utc(),
    )) is None:
        return row
    if row.status == "paid" and admin is not None:
        # 失败后重试重复付款退款时仍要保留其未发课的标记。
        actor = "duplicate" if row.refund_by == "duplicate" else str(admin)
        queue_refund(row, actor, reason)
        adjust_refund_credit(db, row)
    elif row.status == "refunding" and admin is not None:
        # 已在途的退款由后台接管，避免并发点击触发互相矛盾的成功与失败响应。
        return row
    if row.status != "refunding" or not row.refund_reason:
        raise HTTPException(409, "当前订单不可退款")
    # 先登记退款，再访问网关。进程中断或 502 时后台可继续用同一单号确认结果。
    row.refund_next_at = now_utc() + timedelta(minutes=1)
    saved_reason = row.refund_reason
    db.commit()
    try:
        status = pay_gateway.refund(settings, number, saved_reason)
    except HTTPException as error:
        if error.status_code == 400:
            # 网关明确拒绝时停止自动重试，保留操作人和原因供人工核查。
            db.refresh(row, with_for_update=True)
            if row.status == "refunding":
                adjust_refund_credit(db, row, restore=True)
                row.status, row.refund_next_at = "paid", None
                db.commit()
            logger.error("网关拒绝退款，需人工核查支付单 %s", number)
        raise
    db.refresh(row, with_for_update=True)
    if status == "refunded":
        row.status, row.refund_next_at = status, None
    db.commit()
    return row


def retry_due_refunds(settings: Settings) -> None:
    with Session(get_engine(), expire_on_commit=False) as db:
        numbers = db.scalars(select(Payment.out_trade_no).where(
            Payment.refund_next_at <= now_utc(),
        ).order_by(Payment.refund_next_at).limit(20)).all()
        for number in numbers:
            try:
                refund_payment(db, settings, number)
            except HTTPException as error:
                db.rollback()
                logger.warning("退款确认失败 %s HTTP %s", number, error.status_code)


async def refund_loop(settings: Settings) -> None:
    # 网关没有退款通知。多进程同时扫描时，网关按支付单号保证不会重复退款。
    while True:
        try:
            await asyncio.to_thread(retry_due_refunds, settings)
        except Exception:
            logger.exception("扫描待确认退款失败")
        await asyncio.sleep(10)
