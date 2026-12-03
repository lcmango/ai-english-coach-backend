# 老师列表与试听预约

统一前缀为 `/api/v1`。公开接口无需登录。预约接口使用现有登录 Cookie，浏览器通过同源代理调用。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/tutors` | 查询已上架老师，返回 `id`、`name`、`avatar_url`、`bio` 和 `specialties` |
| GET | `/tutors/{tutor_id}/availability` | 查询未来 21 天可约时段，每项含 `id`、`starts_at` 和 `ends_at` |
| POST | `/trial-bookings` | 登录后提交时段和学习需求，成功时返回回执 |
| GET | `/trial-bookings` | 查询当前学员的预约，最新创建的在前 |
| GET | `/trial-bookings/{booking_id}` | 查询当前学员的指定预约 |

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

首次预约返回 `201`。同一学员重试同一时段时返回 `200` 和原预约。时段关闭、已开始、超出 21 天或被其他学员占用时返回 `409`，前端应刷新可约时段。未登录返回 `401`，找不到时段或预约返回 `404`。

创建接口和查询接口使用同一份回执结构，包含 `id`、`status`（`confirmed`）、`tutor`、`slot`、`needs`、`created_at` 和 `meeting_url`。运营未配置上课链接时，`meeting_url` 为 `null`。

## 录入老师与排期

由运营在数据库录入实际老师和时段。老师资料核对后设置 `tutors.is_published = true`。在 `trial_slots` 中录入对应的 `tutor_id` 和带时区的 `starts_at`，每个时段 25 分钟，开始时间须落在 UTC 整点或半点。录入时为老师和时段各提供独立 UUID。已预约时段保留原老师与开始时间，便于回执查询。上课链接可写入 `trial_slots.meeting_url`，只有该时段的预约学员能通过接口取到。
