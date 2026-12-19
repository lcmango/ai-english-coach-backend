# 老师课时包与电脑网页支付

所有请求走本站同源接口。学员下单和查单携带登录 Cookie，运营接口使用独立后台 Cookie。前端不接触网关密钥。金额为整包人民币分，每次正式课消耗该老师的 1 节课时。

## 老师定价

运营通过 `PUT /api/v1/admin/tutors/{id}/pricing` 同时提交两个字段，例如 `{"unit_amount":10000,"purchase_enabled":true}`。单价为人民币分，关闭时可以保留价格或传 null。公开老师列表 `GET /api/v1/tutors` 和详情 `GET /api/v1/tutors/{tutor_id}` 以及后台列表和详情均返回这两个字段。

升级时沿用最低在售单节价，没有在售单节包的老师需手动定价并开放。原单节包仍参与 1 节优惠，涨价时请检查是否需要下架。

## 选择课时包

老师详情页请求 `GET /api/v1/tutors/{tutor_id}/lesson-packages`。仅返回已公开且开放购课老师的在售商品，按课时数升序，无商品时返回空数组。

```json
[{
  "id": "1a41227e-a90a-41fa-939d-2d28c660a220",
  "tutor_id": "4f6fa52b-dc25-4d01-b67a-734f4f85ca7f",
  "subject": "Alice 正式课十节",
  "quantity": 10,
  "amount": 89900,
  "is_active": true
}]
```

点击固定套餐卡片下单时将选中项的 `id` 作为 `product_id`。如返回的金额或数量与列表不同，先让用户重新确认，再显示付款入口。不要自行计算折扣。

### 自由选择节数和试算

老师 `purchase_enabled=true` 时展示数量加减器，默认 1 节，无需任何套餐。固定套餐入口也按对应节数自动比价。数量为 1～10000 的整数，与后台可配置的课时包节数范围一致。

`GET /api/v1/tutors/{tutor_id}/lesson-packages/quote?quantity=5` 无需登录，不创建订单，也不请求网关。数量改变后重新试算，忽略已过时的响应。返回示例

```json
{
  "tutor_id": "4f6fa52b-dc25-4d01-b67a-734f4f85ca7f",
  "quantity": 5,
  "unit_amount": 10000,
  "amount": 48000,
  "matched_product_id": "96b7e4a0-6291-40da-a7f9-e0da5041ee5f",
  "subject": "Alice 正式课五节"
}
```

- `unit_amount` 是老师配置的单节原价，`amount` 是实际总价，均为分。上例原价 500 元，实际 480 元。
- 只匹配该老师在售且节数完全相同的套餐。若最低套餐价低于单价乘节数，返回对应的 `matched_product_id`，否则此字段为 null。6 节按 6 倍单节价计算，除非有更便宜的 6 节包，不拆成 5+1。
- 试算不锁价。老师未公开或关闭购课返回 404，请刷新老师信息。数量无效或总价超出数据库金额范围返回 422。
- 前端使用 `amount` 展示应付总价。匹配到优惠包可显示优惠提示，**仍按自选方式提交**，不要把 `matched_product_id` 传回下单接口。

### 运营后台配置

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/v1/admin/tutors/{tutor_id}/lesson-packages` | 获取全部商品，包括已下架商品 |
| POST | `/api/v1/admin/tutors/{tutor_id}/lesson-packages` | 创建，201 返回单个商品 |
| PUT | `/api/v1/admin/tutors/{tutor_id}/lesson-packages/{product_id}` | 完整更新，200 返回单个商品 |

POST 和 PUT 传 `{"subject":"Alice 正式课十节","quantity":10,"amount":89900,"is_active":true}`。名称 1～64 字，不含 `/`、`=`、`&` 或控制字符。课时数为 1～10000 的整数，金额为正整数分。`is_active` 缺省为 false，更新时请显式提交。商品不可更换老师。下架只停止新单，已经发出的付款链接仍可能有效，历史订单按下单时的价格和数量履约。

## 1. 下单

`POST /api/v1/pay/orders`，使用学员登录态和 JSON。首次点击支付时生成两个 UUID，保存后再发请求。

| 标识 | 生成及复用规则 |
| --- | --- |
| 请求体 `purchase_id` | 一次购买一个 UUID。换渠道、过期重下仍沿用。下一次独立购买才更换 |
| 请求头 `Idempotency-Key` | 每次发起新支付生成一个 UUID。连点、超时、断网或 502 后原样重试必须复用同一键和请求体 |
| 响应 `out_trade_no` | 本站生成的支付单号，用于查单和退款。一次购买可能有多个支付单号 |

两种购买方式共用同一路径和请求头，以下请求体二选一。修改老师、节数或购买方式时，更换 `purchase_id` 和 `Idempotency-Key`，隐藏旧支付入口。已生成的旧单仍可能付款，不同购买编号之间不会自动去重。

**自由选课**传老师 ID 和总节数，不传商品 ID 或价格。

```json
{
  "tutor_id": "4f6fa52b-dc25-4d01-b67a-734f4f85ca7f",
  "quantity": 5,
  "purchase_id": "f756fa9d-b877-4ea9-851c-764086bf21ea",
  "channel": "wechat"
}
```

下单响应与固定套餐结构相同。自选订单的 `product_id` 是 `custom:<老师UUID>` 字符串，不能当作套餐 UUID 使用。下单返回的节数或金额与试算不一致时，先让学员重新确认，再显示二维码或跳转。重试原请求沿用订单快照，切换渠道遇到调价冲突返回 409。

**固定套餐**只传商品 ID、购买编号和渠道，不能同时传老师或节数。

```http
POST /api/v1/pay/orders
Content-Type: application/json
Idempotency-Key: 2ebc71aa-b772-4d0e-8097-d32b2813dd29

{
  "product_id": "1a41227e-a90a-41fa-939d-2d28c660a220",
  "purchase_id": "58370462-44b0-4678-b4e1-3567af675af4",
  "channel": "wechat"
}
```

两种方式均禁止额外字段。`channel` 可选 `wechat` 或 `alipay`。价格、商品名称、回跳地址均由服务端控制。

微信下单成功示例（HTTP 200）

```json
{
  "out_trade_no": "P1234567890abcdef1234567890abcdef",
  "purchase_id": "58370462-44b0-4678-b4e1-3567af675af4",
  "product_id": "1a41227e-a90a-41fa-939d-2d28c660a220",
  "tutor_id": "4f6fa52b-dc25-4d01-b67a-734f4f85ca7f",
  "quantity": 10,
  "subject": "Alice 正式课十节",
  "amount": 89900,
  "channel": "wechat",
  "status": "pending",
  "created_at": "2026-12-19T08:00:00Z",
  "expire_at": "2026-12-19T08:30:00Z",
  "code_url": "weixin://wxpay/bizpayurl?pr=example"
}
```

- `amount` 单位为分，用 `(amount / 100).toFixed(2)` 展示。时间均为带时区的 ISO 8601 时间。
- 先看 `status`。只有待支付时才展示支付入口。微信用二维码库渲染 `code_url`，禁止直接作为图片地址。
- 支付宝返回 `pay_url`。先把 `out_trade_no` 和 `purchase_id` 存入同一标签页的 `sessionStorage`，再执行 `window.location.href = pay_url`。回跳地址由网关管理员配置。回跳后查单确认结果，不能依据页面参数宣告成功。
- 换渠道时立即隐藏旧码、丢弃旧请求的迟到响应，保留购买编号并换幂等键。旧码可能仍可付款，同一次购买仅第一笔确认到账的款项保留，后续到账自动发起全额退款。
- 下单响应省略空字段。若首次请求超时，先用原键原参数重试，避免重复创建支付单。

## 2. 查询支付状态

`GET /api/v1/pay/orders/{out_trade_no}` 仅本人可查。返回与下单相同的基础字段，不含支付链接。未到账时 `paid_at` 为 null，到账后为时间字符串。下单结果尚未确认时 `expire_at` 可能为 null。

| status | 页面行为 |
| --- | --- |
| pending | 上次查询完成后等待 2～3 秒再查，离开页面即停止。到期时隐藏支付入口并做最后一次查单 |
| paid | 停止轮询，展示支付成功。刷新 `GET /api/v1/lesson-credits?tutor_id={tutor_id}`，以返回的 available 为准 |
| closed | 停止轮询，提示重新下单。临界付款可能稍后变为 paid |
| refunding | 停止付款轮询，提示退款处理中，稍后刷新 |
| refunded | 展示已全额退款，停止轮询 |

`GET /api/v1/pay/orders?purchase_id=58370462-44b0-4678-b4e1-3567af675af4&offset=0&limit=20` 返回本人本地支付记录数组，按创建时间倒序。三个参数均可省略，默认从 0 开始取 20 条，最多 100 条。列表不主动查网关。回跳丢失单号时可用列表恢复，再按单号查单。换渠道后要检查同一次购买的其他支付记录，已有到账就隐藏当前支付入口。

## 3. 运营查单与全额退款

`GET /api/v1/admin/pay/orders` 使用后台登录态。可选参数 `user_id`、`out_trade_no`、`offset`、`limit`。分页规则与学员记录一致，数组各项额外返回学员 ID、网关单号 `order_no`、渠道流水 `trade_no` 和退款原因 `refund_reason`。历史订单可能没有老师和课时数。

`POST /api/v1/admin/pay/orders/{out_trade_no}/refund` 使用运营后台登录 Cookie。提交 JSON `{"reason":"课时包全额退款"}` 或 `{}`，原因 1～26 字。仅限已到账且该包全部课时未冻结、未消耗时原路全退。发起退款先收回该包余额，结果未知时保持不可用，网关明确拒绝后恢复。返回查单结构。

HTTP 200 时仍需看状态。只有 `refunded` 才表示成功。`refunding` 或 502 时后台会继续确认，可使用同一接口刷新。网关明确拒绝退款时返回 400，停止自动重试，需人工核查。重复提交已退款订单不会再次退款。

## 4. 常见错误

| HTTP | 处理建议 |
| --- | --- |
| 400 | 网关明确拒绝，请检查渠道和订单 |
| 401 / 403 | 登录失效、后台权限不足或跨域提交 |
| 404 | 课时包下架、无权查看、单号错误或网关尚未建单。下单超时后使用原请求重试 |
| 409 | 检查同次购买是否已到账、原单是否关闭、幂等键是否冲突或退款状态是否允许 |
| 422 | 检查 UUID、请求头、渠道和多余字段 |
| 502 / 503 | 网关结果未确认或服务未配置。保留原请求信息，避免重复付款 |

错误说明见 `detail`，422 通常为校验错误数组。

## 5. 后端部署与实付验收

1. 在目标库执行 `alembic upgrade head`。网关管理员配置 HTTPS 到账通知地址 `https://业务域名/api/v1/pay/notify`，支付宝回跳地址使用前端结果页。反向代理应原样转发请求体、签名头，无需登录或重定向。
2. 在后端环境配置 `PAY_KEY` 和 `PAY_NOTIFY_SECRET` 并重启。网关协议见 [网关接入说明](API_external-pay.md)。未配置时仍可管理和展示商品，下单返回 503。
3. 在隔离环境使用后台创建低价课时包。**公开上架后所有登录用户都能按标价购买，支付会真实扣款并发课。** 微信、支付宝分别用不同购买编号支付。至少一次暂停查单，验证网关收到 204、余额增加，重发通知不重复发课。
4. 验证其他老师不能使用此包。预约冻结一节，此时退款应返回 409。按规则取消后余额恢复，管理员再申请全额退款。核对支付渠道和课时余额。后台每 10 秒扫描待确认任务，退款处理中或结果未知时约 1 分钟后再次确认。
5. 下架商品，核对公开列表不再展示。不要清空支付密钥或删除历史订单。

本地运行 `python -m unittest discover -s tests` 使用模拟网关。SQLite 不覆盖 PostgreSQL 行锁，部署前还需在隔离 PostgreSQL 库验证双渠道并发到账、预约与退款并发。
