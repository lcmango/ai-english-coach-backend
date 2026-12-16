# 运营后台预约列表

`GET /api/v1/admin/bookings` 统一查询试听和正式课预约。请求使用 [运营后台会话](API_admin-auth.md)，无有效会话返回 `401`。

## 查询参数

| 参数 | 规则 |
| --- | --- |
| `page` | 从 1 开始，默认 1 |
| `page_size` | 默认 20，范围 1 到 100 |
| `starts_from` | 按上课开始时间筛选，包含下界 |
| `starts_before` | 按上课开始时间筛选，不包含上界 |
| `lesson_type` | `trial` 试听课，`formal` 正式课 |
| `status` | 预约状态，见下表 |
| `student_id` | 学员 UUID |
| `tutor_id` | 老师档案 UUID |

所有筛选条件可单独使用，也可组合使用。时间参数使用带时区的 ISO 8601，例如 `2026-12-15T09:00:00+08:00`，URL 查询参数中的加号应编码为 `%2B`。同时传入两个时间边界时，下界必须早于上界。参数不合法返回 `422`。

## 状态枚举

| 状态 | 含义 | 试听 | 正式课 |
| --- | --- | --- | --- |
| `confirmed` | 已确认 | 取消时间为空，包含已过上课时间的未取消试听 | 预约状态为 `confirmed`，包含尚未结算的预约 |
| `cancelled` | 已取消 | 已记录取消时间 | 预约状态为 `cancelled`，包含学员取消和老师取消 |
| `completed` | 已完课 | 无此状态 | 结算为完课 |
| `student_no_show` | 学员缺席 | 无此状态 | 结算为学员缺席 |

选择试听和仅正式课支持的状态时，返回空列表和总数 0。

## 响应

按上课开始时间倒序排列，同一开始时间按课程类型和预约 ID 稳定排序。`total` 为全部筛选条件生效后、分页前的记录数。页码超出范围时 `items` 为空，`total` 仍为筛选后的总数。学员名优先使用昵称，其次使用非纯数字用户名，两者均不可用时返回「学员」。

```json
{
  "items": [
    {
      "id": "76fe5da3-0d9d-4079-8c80-2ddaf35bec95",
      "lesson_type": "trial",
      "student_id": "2d4740f9-c590-44ad-8f9e-1fe52b6ee6fc",
      "student_name": "小林",
      "tutor_id": "df0d26bd-3553-415d-bb5a-d3bffb174dc7",
      "tutor_name": "Mia",
      "starts_at": "2026-12-15T01:00:00Z",
      "ends_at": "2026-12-15T01:25:00Z",
      "status": "confirmed"
    }
  ],
  "total": 1
}
```

## 预约详情

`GET /api/v1/admin/bookings/{lesson_type}/{id}` 使用同一后台会话。路径中的 `lesson_type` 取 `trial` 或 `formal`，`id` 为对应课程类型的预约 UUID。该类型下找不到预约返回 `404`，路径参数格式错误返回 `422`。

详情包含列表单项的全部字段，并返回下列字段：

| 字段 | 规则 |
| --- | --- |
| `meeting_url` | 运营可查看对应时段当前配置的上课链接，包括历史或取消预约；未配置时为 `null` |
| `cancelled_by` | 正式课按取消动作返回 `student`（学员取消）或 `tutor`（老师取消）；未记录取消方时为 `null`，包括试听 |
| `cancelled_at` | 带时区的取消时间；未取消或无时间记录时为 `null` |
| `settlement_result` | 正式课结算为完课或缺席时分别返回 `completed` 或 `student_no_show`；其余为 `null` |
