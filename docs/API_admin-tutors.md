# 运营后台老师查询

三个接口都使用 [运营后台会话](API_admin-auth.md)，无有效会话返回 `401`。路径中的 `id` 是老师档案 ID，与预约列表中的 `tutor_id` 一致。

| 接口 | 查询参数 | 成功响应 |
| --- | --- | --- |
| `GET /api/v1/admin/tutors` | `page`、`page_size`、`keyword`、`is_published` | `items` 和筛选后的 `total`。每项含 `id`、`name`、`avatar_url`、`is_published` |
| `GET /api/v1/admin/tutors/{id}` | 无 | 列表单项字段及简介 `bio`，不存在返回 `404` |
| `GET /api/v1/admin/tutors/{id}/slots` | `page`、`page_size`、`starts_from`、`ends_before` | `items` 和筛选后的 `total`。每项含 `id`、`lesson_type`、`starts_at`、`ends_at`、`status`。老师不存在返回 `404` |

`page` 从 1 开始，默认 1。 `page_size` 默认 20，范围 1 到 100。超出最后一页时返回空 `items`，保留筛选后的 `total`。

老师列表按姓名和 ID 排序。`keyword` 最长 100 字符，去除首尾空白后按姓名做不区分大小写的字面子串匹配。省略 `is_published` 时返回上架和下架老师。头像或简介未设置时返回 `null`。

## 时段范围和状态

`starts_from` 要求时段开始时间大于或等于下界，`ends_before` 要求时段结束时间小于或等于上界。两者均为可选的带时区 ISO 8601 时间，例如 `2026-12-16T09:00:00+08:00`，查询参数中的加号应编码为 `%2B`。两项同时传入时下界必须早于上界。参数不合法返回 `422`。

时段按开始时间升序排列，同一开始时间按课程类型和 ID 排序。试听（`trial`）对应共享网格的单格，时长 25 分钟。正式课（`formal`）由连续两格派生，时长 50 分钟；已有正式课时段保留原 ID 和时间。派生的正式课时段可以与试听共享同一个 ID，前端列表用 `lesson_type` 和 `id` 共同作为键。

按下表从上到下匹配首个状态：

| 状态 | 含义 |
| --- | --- |
| `started` | 已到开始时间，包含历史时段 |
| `occupied` | 与该老师的试听或正式课占用重叠 |
| `closed` | 共享排期未开放、正式课缺少连续开放格，或旧正式课时段长度不支持新预约 |
| `unpublished` | 老师已下架 |
| `outside_booking_window` | 开始时间超出未来 21 天的预约窗口 |
| `available` | 当前按老师排期可预约 |

状态反映老师排期，学员是否有试听资格或正式课余额由对应预约接口检查。
