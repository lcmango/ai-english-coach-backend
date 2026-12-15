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
