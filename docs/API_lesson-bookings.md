# 正式课预约

正式课首版每节 50 分钟。运营赠课仍通用。[付费课时包](API_payments.md)仅限购买时的老师，优先使用该老师最早到账的课时包，再用通用余额。取消退回原包。老师只维护一套半小时开放网格。两格连续开放且前 50 分钟未被预约，才会显示为正式课候选时段。课时目前不过期。学员自助取消须距开课至少 24 小时，恰好到截止时间仍可取消。

## 学员接口

统一前缀为 `/api/v1`。使用现有登录 Cookie，写入请求须同源。所有时间均为带时区的 ISO 8601，UUID 从接口取得。

| 方法 | 路径 | 请求和成功响应 |
| --- | --- | --- |
| GET | `/lesson-credits?tutor_id={tutor_id}` | 预约页使用，返回该老师专属课时和通用账户合计的 available、frozen、consumed。不同老师的结果包含同一份通用余额，不能相加 |
| GET | `/lesson-credits` | `200`，返回 `{"available":3,"frozen":1,"consumed":0}`，未发放时三项均为零 |
| GET | `/tutors/{tutor_id}/lesson-availability` | `200`，返回未来 21 天的可约时段数组，每项结构见下方的 `slot`，按开课时间排序，无结果时返回 `[]` |
| POST | `/lesson-bookings` | 请求头 `Idempotency-Key: <UUID>`，请求体 `{"slot_id":"<时段 UUID>"}`，首次返回 `201` 和预约回执 |
| GET | `/lesson-bookings` | `200`，返回本人预约回执数组，最近创建的在前 |
| GET | `/lesson-bookings/{booking_id}` | `200`，返回本人预约回执 |
| POST | `/lesson-bookings/{booking_id}/cancel` | 无请求体，成功或重复取消返回 `200` 和取消回执 |

创建请求示例：

```http
POST /api/v1/lesson-bookings
Content-Type: application/json
Idempotency-Key: 2d4740f9-c590-44ad-8f9e-1fe52b6ee6fc

{"slot_id":"0ec47a30-c8c8-4310-80b4-205a419b6aeb"}
```

预约回执示例：

```json
{
  "id": "76fe5da3-0d9d-4079-8c80-2ddaf35bec95",
  "tutor_id": "df0d26bd-3553-415d-bb5a-d3bffb174dc7",
  "status": "confirmed",
  "slot": {
    "id": "0ec47a30-c8c8-4310-80b4-205a419b6aeb",
    "starts_at": "2027-01-05T19:00:00+08:00",
    "ends_at": "2027-01-05T19:50:00+08:00"
  },
  "cancellation_deadline": "2027-01-04T19:00:00+08:00",
  "cancelled_at": null,
  "meeting_url": "https://example.com/meeting"
}
```

状态为 `confirmed`、`cancelled`、`completed` 或 `student_no_show`。仅在 `confirmed` 且已配置链接时返回上课链接，其余情况返回 `null`。`cancelled_at` 在取消后返回时间，其他状态为 `null`。

同一个预约操作遇到超时重试时复用原幂等键，同键同参数返回 `200` 和同一预约的当前状态。取消后想重新预约须生成新键。创建后可用减一、冻结加一。取消后冻结减一、可用加一。完课或确认爽约后冻结减一、已消耗加一。前端在创建或取消成功后刷新课时余额。可约列表仅表示老师的可约时间，创建时重新校验余额和排期。

### 错误

业务冲突返回 `409`，格式如下：

```json
{"detail":{"code":"insufficient_lesson_credits","message":"可用课时不足"}}
```

| `detail.code` | 含义 |
| --- | --- |
| `insufficient_lesson_credits` | 可用课时不足 1 节 |
| `lesson_slot_unavailable` | 时段关闭、已开始、超出 21 天，或与试听、正式课预约冲突 |
| `lesson_cancellation_deadline_passed` | 已过自助取消期限 |
| `idempotency_conflict` | 同一幂等键被用于其他时段 |
| `lesson_booking_state_conflict` | 当前状态不允许取消 |

未登录返回 `401`，老师未上架或资源不存在返回 `404`，其他学员的预约也返回 `404`。缺少幂等键或请求参数无效返回 `422`。

## 后台命令

先在目标数据库执行 `alembic upgrade head`。首次部署正式课时需要 PostgreSQL 的 `btree_gist` 扩展权限。共享排期迁移会把旧正式课未来开放的时段补进网格，保留已有网格的状态，以及两类课程的历史预约和上课链接。部署新 API 前先执行迁移。

在已配置 `DATABASE_URL` 的后端环境执行以下命令。用实际 UUID、时间、链接和操作人标识替换示例变量。命令成功时输出记录 UUID。

```bash
python -m app.lesson_admin grant --student-id "$STUDENT_ID" --quantity 4 --reference trial-run-001 --actor "$OPERATOR"
python -m app.lesson_admin set-link --tutor-id "$TUTOR_ID" --starts-at "$STARTS_AT" --meeting-url "$MEETING_URL"
python -m app.lesson_admin settle --booking-id "$BOOKING_ID" --outcome completed --actor "$OPERATOR"
```

- 发放数量只能为 `1` 或 `4`。同一发放单号与相同参数重试返回原记录，参数冲突时拒绝操作。
- 老师在 [共享排期入口](API_trial-bookings.md#老师管理共享开放时间) 开放或关闭时间。后台用 `set-link` 为已有共享时间格设置正式课链接，可以在预约前或预约后配置。开始时间须带时区且为未来的 UTC 整点或半点。
- 结算支持 `completed`、`student_no_show` 和 `tutor_cancelled`。完课和爽约须等开课结束，由操作者确认。老师取消返还课时和排期，不受学员自助取消期限限制。重复提交同一终态只结算一次。

试听和正式课共用老师的数据库排期约束，按 `[开始, 结束)` 判断重叠。正式课余额、流水、预约状态和排期在一次事务内提交。运营录入链接后负责通知老师，学员从预约回执进入课堂。

## 老师课表

`GET /api/v1/tutor/me/bookings` 使用老师的登录 Cookie，按开课时间返回该账号绑定老师的试听和正式课预约，包含取消记录。没登录返回 `401`，未绑定老师档案返回 `403`，没有预约返回 `[]`。

```json
[
  {
    "id": "76fe5da3-0d9d-4079-8c80-2ddaf35bec95",
    "lesson_type": "formal",
    "status": "confirmed",
    "slot": {
      "id": "0ec47a30-c8c8-4310-80b4-205a419b6aeb",
      "starts_at": "2026-12-17T18:30:00+08:00",
      "ends_at": "2026-12-17T19:20:00+08:00"
    },
    "student_display_name": "Mango",
    "meeting_url": null
  }
]
```

`lesson_type` 为 `trial`（试听）或 `formal`（正式课）。试听状态有 `confirmed`、`cancelled`，正式课还可返回 `completed` 和 `student_no_show`。未配置上课链接或预约状态不是 `confirmed` 时，`meeting_url` 为 `null`。学员字段只返回显示名。日历按 `slot.starts_at` 和 `slot.ends_at` 画课，取消记录可作为历史展示。管理开放时间继续使用原排期接口。
