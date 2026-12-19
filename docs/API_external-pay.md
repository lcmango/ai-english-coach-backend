# 其他业务接入网关收款

公司其他业务（域名不同也可以）可以借用网关的微信支付和支付宝收款，不需要接触商户密钥。网关只负责收款、退款和通知，卖什么、怎么发货由业务自己处理。

**Base URL：** `https://api.starvela.cn`

## 流程

1. 用户点付款，**业务后端**调 `POST /pay/external/orders` 下单。
2. 业务前端展示：微信把 `code_url` 渲染成二维码，支付宝整页跳转到 `pay_url`。
3. 用户付款后，网关通知业务后端的 `notify_url`，业务核对后发货。
4. 业务前端轮询**自己的后端**，后端再调查单接口，直到 `status` 变为 `paid`。

> `X-Pay-Key` 可以下单和退款，只能放在后端，不能出现在网页里。

## 一、管理员开通接入方

以下接口需要平台管理员的登录 token（`Authorization: Bearer ...`）。

```bash
curl -X POST https://api.starvela.cn/admin/pay/clients \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"shop","notify_url":"https://shop.example.com/api/pay/notify","return_url":"https://shop.example.com/pay/result"}'
```

返回的 `key` 和 `notify_secret` **只出现这一次**，请安全地交给业务方。两个地址都必须是 https。

| 接口 | 用途 |
|---|---|
| `GET /admin/pay/clients` | 接入方列表 |
| `PATCH /admin/pay/clients/{name}` | 修改地址，或用 `enabled: false` 停用 |
| `POST /admin/pay/clients/{name}/rotate-key` | 同时轮换 `key` 和 `notify_secret`，旧的立即失效 |
| `GET /admin/pay/external-orders` | 查订单和通知状态，可按 `client`、`status`、`trade_no` 等过滤 |
| `GET /admin/pay/external-orders/summary` | 按业务和支付方式汇总，可传 `client`、`since`、`until` |
| `POST /admin/pay/external-orders/{order_no}/renotify` | 重新发送到账通知 |

汇总按到账时间统计，未扣渠道手续费；退款算在原订单的到账时段。`since` 和 `until` 要带时区，放在 URL 里时 `+` 要写成 `%2B`。

## 二、业务后端接口

所有请求都带 `X-Pay-Key: pay_...`。金额单位都是**分**。

### 下单 `POST /pay/external/orders`

| 字段 | 说明 |
|---|---|
| `out_trade_no` | 业务自己的订单号，1～64 位字母、数字、`_`、`-` |
| `subject` | 商品名，显示在支付页面，不能含 `/`、`=`、`&` |
| `amount` | 金额（分） |
| `channel` | `wechat` 或 `alipay` |
| `return_url` | 可选，支付宝付款后跳回的页面，域名须与接入方配置一致 |

```json
{
  "order_no": "B20261216080000a1b2c3d4e5f6",
  "out_trade_no": "A1001",
  "subject": "课程",
  "amount": 1990,
  "channel": "wechat",
  "status": "pending",
  "trade_no": null,
  "expire_at": "2026-12-16T08:30:00+00:00",
  "paid_at": null,
  "code_url": "weixin://wxpay/bizpayurl?pr=xxx"
}
```

- 请求超时或失败时，用**完全相同的参数**重试，不会产生两笔订单。
- 用户换支付方式、改金额或订单过期后，要换一个新的 `out_trade_no`，否则返回 409。建议每次发起支付生成一个，再关联到业务订单。
- 用户换支付方式后，旧的二维码在过期前仍能付款。如果同一业务订单收到两笔钱，业务要退掉其中一笔。

### 查单 `GET /pay/external/orders/{out_trade_no}`

未到账时网关会主动向微信或支付宝查询，建议每 2～3 秒轮询一次。

| `status` | 含义 |
|---|---|
| `pending` | 待支付 |
| `paid` | 已支付 |
| `closed` | 超时关闭。极少数情况下用户在关闭前一刻付款，之后仍会变为 `paid` 并发通知 |
| `refunding` / `refunded` | 退款中 / 已退款 |

### 退款 `POST /pay/external/orders/{out_trade_no}/refund`

只支持全额退款，请求体为 `{"reason": "不想要了"}`，原因可不填，最多 26 字。可以重复调用，不会多退。

- **200**：看 `refund.status`，`success` 为已退款，`processing` 表示处理中，稍后再调一次刷新结果。
- **400**：退款失败，`detail` 是原因。
- **502**：结果未确认，稍后再调一次。

退款结果不发通知。

### 错误码

| 状态码 | 含义 |
|---|---|
| 400 | 支付方式未开通、渠道报错等，看 `detail` |
| 401 | key 无效或接入方已停用 |
| 404 | 订单不存在 |
| 409 | `out_trade_no` 已用于内容不同的订单，或原订单已关闭 |
| 422 | 参数格式不对 |

## 三、到账通知

网关向 `notify_url` 发 POST：

```
X-Pay-Timestamp: 1797408000
X-Pay-Signature: <十六进制签名>

{"event":"order.paid","order_no":"B...","out_trade_no":"A1001","amount":1990,"channel":"wechat","trade_no":"4200...","paid_at":"2026-12-16T08:05:00+00:00"}
```

签名是 `HMAC-SHA256(notify_secret, 时间戳 + "." + 请求体原文)`。必须用**收到的原始请求体**计算，不要解析后再序列化。

```python
import hashlib, hmac, time

def verify(secret: str, headers, raw_body: bytes) -> bool:
    timestamp = headers["X-Pay-Timestamp"]
    if abs(time.time() - int(timestamp)) > 300:
        return False
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, headers["X-Pay-Signature"])
```

业务后端收到后：

1. 验签，失败返回 401。
2. 按 `out_trade_no` 找到自己的订单，核对 `amount`。
3. 发货，并保证**同一订单只发一次**：通知可能重复到达。
4. 10 秒内返回 2xx。其他状态码（包括重定向）和超时都算失败。

失败后会在 15 秒、1 分钟、5 分钟、30 分钟、1 小时、3 小时、6 小时、12 小时后依次重试，仍失败则停止，由管理员重发。

## 四、上线前检查

- 新业务的经营类目在微信和支付宝的签约范围内；支付宝侧先确认新域名是否需要登记。
- 微信和支付宝各付一笔 0.01 元（`amount: 1`），确认能收到通知，再退款。
- 数据表由网关启动时自动创建，不需要新增环境变量。
