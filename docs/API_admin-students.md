# 运营后台学员查询

两个接口都使用 [运营后台会话](API_admin-auth.md)。缺少有效后台会话时返回 `401`。

## 学员列表

`GET /api/v1/admin/students?page=1&page_size=20&keyword=lin`

- `page` 从 1 开始，默认 1。
- `page_size` 默认 20，范围 1 到 100。
- `keyword` 可选，最长 32 个字符。去除首尾空白后按用户名做不区分大小写的字面子串匹配。留空时查询全部学员账号。
- 结果按注册时间倒序排列，同一时间按 ID 倒序排列。当前将未绑定老师档案且未授予后台角色的账号视为学员。列表、总数和详情均使用此规则。
- `total` 是搜索之后、分页之前的总数。超出最后一页时，`items` 为空，`total` 保留搜索后的总数。

```json
{
  "items": [
    {
      "id": "76fe5da3-0d9d-4079-8c80-2ddaf35bec95",
      "username": "lin",
      "display_name": "小林",
      "created_at": "2026-12-15T06:30:00Z"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

旧账号的 `username` 可能为空，未填写昵称时 `display_name` 为 `null`。带时区的 `created_at` 表示注册时间。分页或搜索参数不合法时返回 `422`。

## 学员详情

`GET /api/v1/admin/students/{id}`

返回列表单项的全部字段，并附带 `lesson_credits`，单位为节：

```json
{"lesson_credits": {"available": 3, "frozen": 1, "consumed": 0}}
```

`available` 是可预约课时，`frozen` 是已预约待结算课时，`consumed` 是已消耗课时。没有余额记录时三项均为 0。ID 不存在或不属于学员时返回 `404`，ID 格式错误返回 `422`。

## 发放正式课时

`POST /api/v1/admin/students/{id}/lesson-credits/grants`

请求头 `Idempotency-Key` 填 UUID。一次发放操作遇到网络错误时沿用原键，发放下一笔时生成新键。请求体示例：

```json
{"quantity": 4, "reason": "线下收款已确认"}
```

数量只接受 1 或 4，原因去除首尾空白后须有 1 到 500 个字符。后台会话决定操作人。首次发放返回 `201`，同一管理员以原键和原参数重试返回 `200`，两者都返回 `event` 和当前 `lesson_credits`。同键用于其他参数时返回 `409`，错误码为 `lesson_credit_grant_conflict`。

## 查询课时流水

`GET /api/v1/admin/students/{id}/lesson-credit-events?page=1&page_size=20`

返回 `items`、`total`、`page`、`page_size`，最近的流水排在前面。发放结果中的 `event` 与列表单项结构相同：

```json
{
  "id": "76fe5da3-0d9d-4079-8c80-2ddaf35bec95",
  "booking_id": null,
  "reference": "admin-api:2d4740f9-c590-44ad-8f9e-1fe52b6ee6fc",
  "phase": "grant",
  "source": "admin_grant",
  "actor": "df0d26bd-3553-415d-bb5a-d3bffb174dc7",
  "reason": "线下收款已确认",
  "available_delta": 4,
  "frozen_delta": 0,
  "consumed_delta": 0,
  "created_at": "2026-12-15T06:30:00Z"
}
```

付费课时流水的 `source` 包含 `payment`（到账发课）、`refund`（申请退款收回课时）、`restore`（退款失败恢复）。其他 `source` 区分后台发放（`admin_grant`）、命令行发放（`cli_grant`）、预约冻结（`freeze`）及结算结果（`student_cancelled`、`tutor_cancelled`、`completed`、`student_no_show`；缺少终态时为 `settle`）。`actor` 为操作人标识，后台发放使用管理员账号 ID。历史发放和预约流水的 `reason` 可以为空。三个 `delta` 字段表示本次操作的有符号变动量。

两个接口对不属于学员的 ID 返回 `404`。部署 API 前先迁移至 `0016_lesson_credit_reason`。
