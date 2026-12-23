# 导师入驻接口设计

配套 [PostgreSQL 表结构](tutor-applications.sql)。以下路径均省略 /api/v1。申请人使用现有用户会话，后台使用 require_admin。写请求沿用 check_origin。私有响应设置 Cache-Control: no-store。

## 接口及用途

| 方法与路径 | 调用方及行为 | 成功响应 |
| --- | --- | --- |
| GET /tutor-applications/draft | 读取本人草稿 | 200，部分资料或 null |
| PUT /tutor-applications/draft | 替换本人草稿 | 204 |
| DELETE /tutor-applications/draft | 丢弃本人草稿 | 204 |
| POST /tutor-applications/{id}/withdraw | 本人撤回指定待审申请，无请求体 | 200，申请摘要 |
| GET /tutor-applications/notifications | 本人未读审核结果 | 200，申请摘要数组 |
| POST /tutor-applications/notifications/{id}/read | 按申请 UUID 确认已读，无请求体 | 204 |
| POST /tutor-applications/uploads | 登录用户上传单个文件，必传查询参数 kind | 200，见上传示例 |
| POST /tutor-applications | 登录用户首次提交或驳回、撤回后完整重提 | 201，返回申请摘要 |
| GET /tutor-applications/me | 登录用户查自己的最新申请，含回填资料及驳回原因 | 200，申请详情，无记录返回 null |
| GET /tutor-applications/history | 登录用户分页查询本人历次申请 | 200，返回 items、total |
| GET /tutor-applications/history/{id} | 登录用户查看本人指定申请 | 200，申请详情 |
| GET /admin/tutor-applications | 管理员按申请人和状态分页，默认待审 | 200，返回 items、total |
| GET /admin/tutor-applications/{id} | 管理员按申请 UUID 查看本次快照及附件 | 200，申请详情 |
| POST /admin/tutor-applications/{id}/review | 管理员审核指定申请，禁止自审 | 200，返回更新后的申请摘要 |
| PUT /admin/tutors/{id}/publication | 管理员上架或下架，传入 `{"is_published":true}` 或 false | 200，返回后台老师详情 |
| GET /tutors/{tutor_id} | 扩展已有公开详情，只展示已上架档案 | 200，原有字段及新增公开字段 |

## 前端接入顺序

1. 先查 `/auth/me`，已绑定导师进入工作台。未绑定时按最新申请状态展示入口。草稿不改变申请状态，也不会进入审核队列。
2. 未申请、已撤回或已驳回时优先加载草稿。没有草稿时用 `/tutor-applications/me` 的 profile 回填上次资料。每次提交都要重新核对协议版本并勾选同意。
3. 待审时只读展示。点击撤回后需二次确认，再用当前申请 ID 请求撤回，无需原因。成功后状态变为 withdrawn，记录 withdrawn_at，审核字段为空。旧记录和正式附件保留。管理员列表刷新后移出待审队列。
4. 审核和撤回按相同顺序锁定账号与申请，先成功者生效。另一方收到 409 后刷新详情，不能拿旧 ID 操作新申请。非本人撤回返回 404。已通过的申请不能撤回，导师退出另行处理。

### 草稿与重提

PUT 请求示例为 `{"name":"Lynn","teaching_years":3}`。使用 profile 的字段和校验规则，可省略未填项，禁止传 agreement_accepted。每个账号只有一份草稿，PUT 整体替换，前端应串行保存并发送当前全部已填内容。多端以最后成功写入为准。待审、通过或已绑定时保存返回 409。

草稿仅存文件键，临时文件仍受 S3 生命周期限制，过期需重新上传。提交始终发送完整申请。提交成功在同一事务内清除草稿，失败保留草稿。丢弃草稿不删除申请历史。

### 提交频率

默认同一账号相邻提交至少间隔 60 秒，滚动 24 小时最多成功提交 5 次。由正整数环境变量 `TUTOR_SUBMISSION_INTERVAL_SECONDS` 和 `TUTOR_SUBMISSION_DAILY_LIMIT` 控制。使用已有申请时间索引，撤回和驳回仍计数，草稿、上传与失败请求不计数。超限返回 429，detail 给出可提交时间，Retry-After 响应头为向上取整的等待秒数。

### 站内审核通知

登录或返回入驻页时拉取 notifications，按申请 ID 去重。通过和驳回均产生未读结果，驳回显示 rejection_reason。按提交时间倒序最多返回 20 条，展示并确认后逐条调用 read，再拉取剩余结果。重复确认返回 204，非本人或未审核记录返回 404。读取详情不会自动标为已读。迁移前的审核结果默认已读。此接口不发送短信或邮件。

## 通过后端上传附件

`POST /api/v1/tutor-applications/uploads?kind=avatar` 使用登录 Cookie，Content-Type 设置为实际 MIME（例如 image/png）。请求体直接发送文件字节，不做 Base64 编码或表单封装。每个文件单独请求，上传成功后将响应的 key 填入申请对应字段。

| kind | 允许的 MIME 类型 | 单文件上限 | 数量 |
| --- | --- | --- | --- |
| avatar | image/jpeg、image/png、image/webp | 5 MiB | 必填 1 张 |
| certificate | image/jpeg、image/png、application/pdf | 10 MiB | 0～5 份 |
| video | video/mp4、video/quicktime | 100 MiB | 0～1 个，30～120 秒 |

响应示例

```json
{"key":"staging/verified/用户ID/avatar/32位随机十六进制串"}
```

1. 后端先验证登录会话，按用途限制类型和字节数，校验实际内容及视频时长后写入私有临时目录。浏览器不直接向 S3 上传。
2. 提交时校验账号、文件用途及已验证目录，旧版直传临时键需要重新上传。驳回或撤回后重提时可复用本人上次申请的同类正式附件。
3. S3 在桶内复制到正式目录，避免视频重复经过服务器。临时目录需配置生命周期，正式目录不设自动过期，提交中断产生的无引用副本需另行核对清理。
4. 桶保持私有。申请详情为本人或管理员生成 10 分钟有效的预览链接，过期重新查询。证书始终仅限这两类访问者。

## 提交申请

```json
{
  "real_name":"林晓",
  "contact":"lin@example.com",
  "nationality":"中国",
  "time_zone":"Asia/Shanghai",
  "education":"英语教育本科",
  "english_level":"雅思 8 分",
  "teaching_years":3,
  "experience":"三年成人英语小班教学",
  "name":"Lynn",
  "bio":"我喜欢通过模拟会议帮你练习英语表达。",
  "specialties":["business"],
  "teaching_style":"情景对话与课后反馈",
  "target_students":"希望提升会议表达的职场人士",
  "languages":["中文","英语"],
  "avatar_key":"staging/verified/用户ID/avatar/32位随机十六进制串",
  "video_key":null,
  "certificate_keys":[],
  "agreement_version":"v1",
  "agreement_accepted":true
}
```

字段含义见 SQL 列注释。教学经历最多 4000 字，自我介绍最多 2000 字，教学风格和适合学员各最多 1000 字。图片最多 2500 万像素，视频画面最多 4096 × 2160 像素总量。除 video_key、certificate_keys 外均必填。字符串去除首尾空白后不能为空，数组元素去重且非空，时区使用 IANA 名称。擅长方向沿用前端编码，示例仅示意。协议必须明确勾选且版本有效，确认时间取提交时间。禁止传入账号、审核结果、定价及上架字段。

申请摘要示例

```json
{
  "id":"0d0316b7-9a2a-4916-8cbd-2d8038188988",
  "status":"pending",
  "submitted_at":"2026-12-22T02:00:00Z",
  "withdrawn_at":null,
  "reviewed_at":null,
  "rejection_reason":null,
  "tutor_id":null
}
```

详情在摘要上增加 profile 和 previews。profile 与提交结构一致，文件键替换为正式键，省略 agreement_accepted，重提需重新勾选。previews 包含 avatar_url、video_url 和 certificate_urls，证书顺序与键一致。后台详情额外返回 user_id 和 reviewer_id。最新记录按 submitted_at、id 倒序取首条。

## 我的申请记录

`GET /api/v1/tutor-applications/history?page=1&page_size=20` 包含最新申请和历次重提记录，覆盖 pending、approved、rejected、withdrawn，按 submitted_at、id 倒序。page 默认 1，范围 1～2147483647，page_size 默认 20，范围 1～100。

total 为本人申请总数，items 每项为上述摘要加 name、teaching_years，不含联系方式和附件。无记录时返回 `{"items":[],"total":0}`，超出末页时 items 为空，total 保持实际总数。

用列表中的申请 UUID 请求 `GET /api/v1/tutor-applications/history/{id}`，返回结构与 /me 有记录时一致，展示该次提交的资料、预览链接及审核结果。查看历史不会改变重提规则，只有最近一次被驳回或撤回的申请可复用附件。

未登录返回 401，分页参数或 UUID 格式错误返回 422。申请不存在或属于其他账号时统一返回 404。

## 后台审核

从后台详情获取 user_id，再请求 `GET /api/v1/admin/tutor-applications?user_id={user_id}&status=all&page=1&page_size=10` 查询该账号的全部申请（含当前记录）。用每项的 id 请求 `GET /api/v1/admin/tutor-applications/{id}` 查看当次资料和审核人。无匹配时 items 为空、total 为 0，非法 UUID 或状态返回 422。

列表参数 status 支持 pending（默认）、approved、rejected、withdrawn、all（全部状态）。可选参数 user_id 为申请人账号 UUID，与状态同时生效，省略时查询所有申请人。page 从 1 开始，page_size 默认 20、最大 100。按提交时间和 ID 倒序，items 每项为摘要加 name、teaching_years，列表不返回附件及联系方式。

通过请求

```json
{"decision":"approved"}
```

驳回请求

```json
{"decision":"rejected","rejection_reason":"请补充清晰的证书照片，当前图片无法辨认发证机构。"}
```

- 仅 pending 可审核。提交与审核均在事务内先锁申请人账号，审核再锁申请行并重新检查状态。已有导师档案或待审、已通过记录时禁止再次申请。驳回原因去空白后 1～500 字，通过时禁止填写。
- 通过时在同一事务内创建 tutors，绑定原 user_id，复制 name、bio、specialties、avatar_key、video_key、teaching_style、target_students、languages。回写 tutor_id、审核人、时间和状态。失败全部回滚，账号绑定唯一冲突返回 409，禁止覆盖已有档案。
- 原登录账号和学员数据保留。前端刷新账号信息获取 is_tutor。沿用现有默认值，暂不上架、单价为空、关闭购买。运营继续使用既有定价和上架接口，排期沿用原流程。
- 驳回只记录审核决定，允许新建申请，保留原快照。旧申请 ID 不能审核新申请。

## 公开档案与错误处理

老师列表和详情的 avatar_url 优先使用头像键签名，旧档案沿用原 URL。详情增加 teaching_style、target_students、languages 和 video_url，缺失时语言返回空数组，其他新增字段返回 null。视频仅在详情签发 10 分钟链接，下架后停止签发，已签发链接到期失效。价格沿用 unit_amount（人民币分）。公开接口不返回申请表、对象键字段或证书链接。

错误沿用 FastAPI detail。401 表示未登录，403 表示权限不足、来源不合法或自审，404 表示申请不存在或公开导师不可见，409 表示重复提交、重复审核、账号已绑定或协议版本过期，422 表示资料或文件校验失败，503 表示对象存储不可用。


## 部署

安装 requirements.txt 后运行 `alembic upgrade head`，迁移至 0025_tutor_workflow 或更高版本。存在撤回记录或草稿时，0025 会拒绝降级以保护数据。使用现有 AWS 配置，存储桶保持私有，上传无需配置浏览器到 S3 的跨域 POST。服务账号需读写 staging/verified/ 和 tutor-applications/ 前缀。各层反向代理须允许至少 100 MiB 请求体并留足上传时间，后端需有可写的临时目录。前后端须同步发布。协议版本由 TUTOR_AGREEMENT_VERSION 设置，默认 v1，发布时与前端展示版本保持一致。
