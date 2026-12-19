"""网关边界。只访问固定 HTTPS 主机，不跟随重定向，不透传渠道报错或密钥。"""
import hmac
import json
import re
import time
from http.client import HTTPException as ProtocolError, HTTPSConnection
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import ValidationError

from app.config import Settings
from app.schemas.payment import GatewayOrder, PaidNotice


def verify_notice(settings: Settings, timestamp: str, signature: str, body: bytes) -> PaidNotice:
    if not settings.pay_notify_secret:
        raise HTTPException(503, "支付通知尚未配置")
    # 先限制时间戳格式，避免非数字、超长数字和非 ASCII 签名引发转换异常。
    if not re.fullmatch(r"[0-9]{1,12}", timestamp) or abs(time.time() - int(timestamp)) > 300:
        raise HTTPException(401, "支付通知时间无效")
    # 空格、字段顺序和中文转义都是签名的一部分，验签前绝不能解析再序列化。
    expected = hmac.new(
        settings.pay_notify_secret.get_secret_value().encode(),
        timestamp.encode() + b"." + body, "sha256",
    ).hexdigest()
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise HTTPException(401, "支付通知签名无效")
    try:
        return PaidNotice.model_validate_json(body)
    except ValidationError:
        raise HTTPException(400, "支付通知内容无效") from None


def request(settings: Settings, path: str, payload: dict | None = None) -> dict:
    if not settings.pay_key:
        raise HTTPException(503, "支付网关尚未配置")
    conn = HTTPSConnection("api.starvela.cn", timeout=5)
    try:
        headers = {"X-Pay-Key": settings.pay_key.get_secret_value(), "Content-Type": "application/json"}
        body = json.dumps(payload).encode() if payload is not None else None
        conn.request("POST" if body else "GET", "/pay/external/orders" + path, body, headers)
        response = conn.getresponse()
        if response.status == 409:
            raise HTTPException(409, "支付单冲突或已关闭")
        if response.status == 400:
            raise HTTPException(400, "网关拒绝请求，请核对订单或支付渠道")
        if response.status == 404:
            raise HTTPException(404, "网关尚未找到该支付单")
        if not 200 <= response.status < 300:
            raise HTTPException(502, "网关请求未确认，请稍后重试")
        data = json.loads(response.read(65536))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (OSError, ProtocolError, ValueError, RecursionError):
        raise HTTPException(502, "网关响应异常，请稍后重试") from None
    finally:
        conn.close()


def order(settings: Settings, number: str, payload: dict | None = None) -> GatewayOrder:
    data = request(settings, "" if payload else "/" + number, payload)
    try:
        result = GatewayOrder.model_validate(data)
        # 前端将直接跳转链接，只允许对应渠道的协议。查单、已付款重试都无需支付参数。
        if payload and result.status == "pending":
            if result.channel == "wechat":
                if not (result.code_url or "").startswith("weixin://"):
                    raise ValueError
            else:
                url = urlsplit(result.pay_url or "")
                if url.scheme != "https" or not url.hostname or url.username is not None:
                    raise ValueError
        if result.status == "paid" and (not result.paid_at or not result.trade_no):
            raise ValueError
        return result
    except (ValidationError, ValueError):
        raise HTTPException(502, "网关订单数据异常") from None


def refund(settings: Settings, number: str, reason: str) -> Literal["refunded", "refunding"]:
    data = request(settings, f"/{number}/refund", {"reason": reason})
    result = data.get("refund")
    if isinstance(result, dict):
        if result.get("status") == "success":
            return "refunded"
        if result.get("status") == "processing":
            return "refunding"
    raise HTTPException(502, "退款结果未确认")
