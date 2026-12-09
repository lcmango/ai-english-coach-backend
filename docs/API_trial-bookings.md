# 老师列表与试听预约

统一前缀为 `/api/v1`。公开接口无需登录。预约接口使用现有登录 Cookie，浏览器通过同源代理调用。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/tutors` | 查询已上架老师，返回 `id`、`name`、`avatar_url`、`bio` 和 `specialties` |
| GET | `/tutors/{tutor_id}/availability` | 查询未来 21 天可约时段，每项含 `id`、`starts_at` 和 `ends_at` |
| POST | `/trial-bookings` | 登录后提交时段和学习需求，成功时返回回执 |
| GET | `/trial-bookings` | 查询当前学员的预约，最新创建的在前 |
| GET | `/trial-bookings/{booking_id}` | 查询当前学员的指定预约 |
| POST | `/trial-bookings/{booking_id}/cancel` | 取消当前学员的指定预约，返回更新后的回执 |
| GET | `/tutor/me/trial-bookings` | 查询当前老师名下的试听预约 |
| GET | `/tutor/me/trial-slots` | 查询当前老师未来 21 天的试听时段 |
| POST | `/tutor/me/trial-slots` | 新增当前老师的试听可约时段 |
| PATCH | `/tutor/me/trial-slots` | 一次保存当前老师的多项时段变更 |
| POST | `/tutor/me/trial-slots/{slot_id}/close` | 关闭当前老师尚未被预约的试听时段 |
| POST | `/tutor/me/trial-slots/{slot_id}/reopen` | 重新开放当前老师已关闭的试听时段 |

老师和时段使用 UUID，前端应使用接口返回值。时间是带时区的 ISO 8601 字符串，前端可转换为学员本地时间。公开老师列表和可约时段为空时返回 `[]`。

## 创建预约

请求示例：

```json
{
  "slot_id": "f106f5fb-2e13-405a-80ca-75004c0fc334",
  "needs": {"audience": "adult", "level": 1, "goal": 0}
}
```

- `audience` 使用 `child`（少儿）或 `adult`（成人）。
- `level` 使用 0（入门）、1（基础交流）、2（进阶）。
- `goal` 从 0 到 5，依次表示口语、发音、听力、职场、旅行、面试。

首次预约返回 `201`。同一学员重试同一时段时，有未取消的预约则返回 `200` 和原预约。时段关闭、已开始、超出 21 天或被其他学员占用时返回 `409`，前端应刷新可约时段。未登录返回 `401`，找不到时段或预约返回 `404`。

创建、查询和取消使用同一份回执结构，包含 `id`、`status`、`tutor`、`slot`、`needs`、`created_at`、`cancellation_deadline`、`cancelled_at` 和 `meeting_url`。状态为 `confirmed` 或 `cancelled`。未取消时 `cancelled_at` 为 `null`。预约已取消或运营未配置上课链接时，`meeting_url` 为 `null`。

## 取消预约

`POST /trial-bookings/{booking_id}/cancel` 无需请求体。服务器用当前时间校验，截止时间为 `slot.starts_at - 24 小时`，恰好到达截止时间仍可取消。取消成功返回 `200` 和 `cancelled` 回执。重复调用返回相同的取消时间，即使已过截止时间。

- 未登录返回 `401`。预约不存在或属于其他学员时返回 `404`。预约仍为 `confirmed` 且已过截止时间时返回 `409`。
- 取消后预约仍会出现在列表和详情中。时段若仍开放且满足可约条件，会重新出现在可约列表中。
- 前端可用 `status` 和 `cancellation_deadline` 判断是否显示取消入口。学员选择距开课不足 24 小时的时段时，可在提交前根据 `starts_at` 提示「此时段预约后无法自助取消」。

## 录入老师与排期

由运营在数据库录入实际老师和时段。老师资料核对后设置 `tutors.is_published = true`。在 `trial_slots` 中录入对应的 `tutor_id` 和带时区的 `starts_at`，每个时段 25 分钟，开始时间须落在 UTC 整点或半点。录入时为老师和时段各提供独立 UUID。已预约时段保留原老师与开始时间，便于回执查询。上课链接可写入 `trial_slots.meeting_url`，未取消预约的学员和对应授课老师可通过各自的接口取到。

## 老师的试听课表

运营将老师的登录账号 ID 写入 `tutors.user_id`。每个账号最多绑定一个档案。`GET /api/v1/auth/me` 返回 `is_tutor`，前端可据此展示课表入口。老师档案的公开上架状态只影响公开展示与新预约。

`GET /api/v1/tutor/me/trial-bookings` 使用当前登录 Cookie，按开课时间升序返回老师自己的预约（含取消记录）。未登录返回 `401`，账号未绑定老师档案返回 `403`，没有预约时返回 `[]`。

每项包含 `id`、`status`、`slot`（`id`、`starts_at`、`ends_at`）、`student_display_name` 和 `meeting_url`。已取消的预约返回空链接。显示名优先使用运营填写的 `users.display_name`，其次使用非纯数字用户名，缺省显示「学员」。返回字段不含邮箱和手机号。

## 老师管理试听可约时间

这些接口均使用登录 Cookie，后端根据账号绑定确定老师。未登录返回 `401`，未绑定老师档案返回 `403`。写入请求须同源。未上架老师也能管理自己的时段，上架后符合条件的时段才会公开给学员。

- `GET /tutor/me/trial-slots` 按开始时间升序列出未来 21 天内的时段，包括开放、关闭和已预约时段。无时段时返回 `[]`。
- `POST /tutor/me/trial-slots` 接收 `{"starts_at":"2026-12-08T19:30:00+08:00"}`。开始时间需带时区，换算为 UTC 后须在整点或半点，且晚于当前时间、最多提前 21 天。单个时段固定 25 分钟。成功返回 `201`，时间无效返回 `422`，同一老师已有相同开始时间的时段时返回 `409`。上课链接仍由运营配置。
- `POST /tutor/me/trial-slots/{slot_id}/close` 无需请求体。关闭后时段从学员的可约列表消失。学员取消预约只释放占用，时段的开放状态由老师管理。
- `POST /tutor/me/trial-slots/{slot_id}/reopen` 无需请求体。用已关闭时段的原 `slot_id` 调用，保留上课链接和历史预约。重新开放后，已上架老师的该时段会出现在学员下一次获取的可约列表中，前提是尚未被重新预约。

关闭和重新开放成功均返回 `200`。时段已处于目标状态时，重复请求返回当前状态。时段不存在或属于其他老师时返回 `404`。实际切换状态时，已开始或存在未取消预约返回 `409`。重新开放还要求时段在未来 21 天内，超出窗口返回 `409`。

列表中的每项与写入成功的响应结构相同，包含 `id`、`starts_at`、`ends_at`、`is_open` 和 `is_booked`。有未取消的预约时 `is_booked` 为 `true`。老师端可按当前状态显示「关闭」或「重新开放」，两种按钮都只在尚未开始且 `is_booked` 为 `false` 的时段显示。成功后用响应更新对应时段，收到 `409` 时刷新时段列表。渲染时用时段状态决定能否接预约，已取消预约可以作为历史展示。

### 批量保存时间网格

`PATCH /api/v1/tutor/me/trial-slots` 接收 1–100 个有变化的格子，未提交的格子保持原状态。使用带时区的开始时间，换算为 UTC 后须在整点或半点。同一时刻只能提交一次，时间格式或重复项等参数错误返回 `422`。

```json
{
  "changes": [
    {"starts_at": "2026-12-08T18:00:00+08:00", "is_open": true},
    {"starts_at": "2026-12-08T18:30:00+08:00", "is_open": false}
  ]
}
```

`true` 新增或重新开放，`false` 关闭。时段已处于目标状态时可安全重试，关闭从未新增的格子也视为成功。重新开放和关闭沿用原时段 ID。成功返回 `200`，响应为本次提交中已有记录的格子，按开始时间排序，结构与时段列表一致。

有冲突时返回 `409`，整批回滚。响应的 `detail.conflicts` 按开始时间列出冲突。原因包括 `booked`（切换状态时已有有效预约）、`started`（时段已开始）和 `outside_booking_window`（超出未来 21 天）。

```json
{
  "detail": {
    "message": "部分时段无法保存，已撤销本次全部修改",
    "conflicts": [{"starts_at": "2026-12-08T10:30:00Z", "reason": "booked"}]
  }
}
```

收到 `409` 后刷新老师的时段列表，用同一时刻匹配冲突格，锁定已预约的格子，并保留其他未保存的修改供老师确认后重试。
