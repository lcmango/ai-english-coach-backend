# Popcorn 学员认证 API 前端接入文档

本文覆盖网站首版的注册、密码登录、读取当前学员、更新联系方式和退出。注册时填写用户名、密码，以及邮箱或手机号二选一。填写后可用用户名或该联系方式与同一个密码登录。

## 接入约定

| 项目 | 约定 |
| --- | --- |
| 浏览器接口前缀 | 同源路径 `/api/v1/auth` |
| 后端开发地址 | `http://127.0.0.1:8000` |
| 交互式文档 | `http://127.0.0.1:8000/docs` |
| OpenAPI | `http://127.0.0.1:8000/openapi.json` |
| 请求格式 | 有请求体时发送 `Content-Type: application/json` |
| 登录状态 | 浏览器保存和发送 `peiyu_session` Cookie |
| 学员标识 | 以响应中的 `id` 为准，修改联系方式后 ID 保持一致 |

### Cookie 与反向代理

注册和登录成功后，响应通过 `Set-Cookie` 设置 `HttpOnly`、`SameSite=Strict`、`Path=/` 的会话 Cookie，有效期为 7 天。令牌由浏览器管理，前端用 `GET /me` 判断登录状态。生产环境通过 HTTPS 使用默认的 `AUTH_COOKIE_SECURE=true`。本机使用 HTTP 联调时，后端可设置 `AUTH_COOKIE_SECURE=false`。

官网以相对路径调用 API。部署代理应转发请求的 `Cookie` 和响应的 `Set-Cookie`，并让 FastAPI 感知浏览器访问的外部协议与主机。写接口会比较请求中的 `Origin` 与 FastAPI 识别的来源，转发配置不一致时会返回 `403`。本地 Next.js 与 FastAPI 分别运行在两个端口时，也应通过同源代理联调。

## 接口列表

下表路径均相对于 `/api/v1/auth`。

| 方法 | 路径 | 请求体 | 成功响应 | 会话要求 |
| --- | --- | --- | --- | --- |
| POST | `/register` | `username`、`password`、`contact` | `201`，学员对象并设置 Cookie | 公开 |
| POST | `/password/login` | `identifier`、`password` | `200`，学员对象并设置 Cookie | 公开 |
| GET | `/me` | 无 | `200`，学员对象 | 需要登录 |
| PUT | `/me/contact` | `kind`、`value` | `200`，联系方式对象 | 需要登录 |
| PATCH | `/me/profile` | `username` 和 `contact`，至少提供一项 | `200`，更新后的账号资料 | 需要登录 |
| PUT | `/me/password` | `current_password`、`new_password` | `204`，空响应并清除 Cookie | 需要登录 |
| POST | `/logout` | 无 | `204`，空响应并清除 Cookie | 无有效会话时也可调用 |

### 注册

`POST /api/v1/auth/register`

```json
{
  "username": "popcorn_learner",
  "password": "example-passphrase-2026",
  "contact": {
    "kind": "email",
    "value": "Learner@example.com"
  }
}
```

| 字段 | 校验与行为 |
| --- | --- |
| `username` | 必填。接受 3–32 个 ASCII 字母（含大小写）、数字或下划线，原样保存。中国大陆 11 位手机号格式不能作为用户名。 |
| `password` | 必填，12–128 个字符。按用户原始输入发送，保留空格和大小写。 |
| `contact.kind` | 必填，`email` 或 `phone`。 |
| `contact.value` | 必填。邮箱经格式检查并转小写。手机号支持带 `+` 的国际格式，中国大陆 11 位手机号会补 `+86`。手机号中的空格和短横线会被移除。 |

用户名、邮箱和手机号各自唯一。重复占用返回 `409`。注册成功后自动登录，响应示例：

```json
{
  "id": "3fdd9811-06b8-4b40-8640-4ec55c230ba2",
  "username": "popcorn_learner",
  "email": "learner@example.com",
  "contact": {
    "kind": "email",
    "value": "learner@example.com",
    "verified": false
  }
}
```

### 密码登录

`POST /api/v1/auth/password/login`

```json
{
  "identifier": "learner@example.com",
  "password": "example-passphrase-2026"
}
```

`identifier` 可以是用户名、账号当前的邮箱或手机号。用户名区分大小写，客户端按原样提交。邮箱和手机号沿用各自的规范化规则。登录密码字段接受 1–128 个字符，以兼容原有凭据。成功后返回与注册相同结构的学员对象，并设置会话 Cookie。账号不存在或密码不匹配统一返回 `401`。后端兼容旧请求的 `username` 字段，新前端统一发送 `identifier`。

### 查询当前学员

`GET /api/v1/auth/me`

浏览器携带 Cookie。登录有效时返回学员对象，未登录、退出或会话过期时返回 `401`。接口省略无值字段。前端用 `id` 关联学员状态，渲染前检查 `username`、`email`、`phone` 和 `contact` 是否存在。旧短信账号可能暂时没有用户名。

### 更新联系方式

`PUT /api/v1/auth/me/contact`

```json
{
  "kind": "phone",
  "value": "13800138000"
}
```

成功响应：

```json
{
  "kind": "phone",
  "value": "+8613800138000",
  "verified": false
}
```

更新会替换原联系方式。把邮箱换成手机号后，旧邮箱即从当前密码登录标识中移除，用户名和密码可照常使用。新值默认未验证。重复保存同一个规范化值会保留已有验证状态。接口只返回联系方式，保存后可重新请求 `/me` 同步完整学员状态。

### 修改个人资料

`PATCH /api/v1/auth/me/profile` 可只提交 `{"username":"Mia"}`、只提交 `{"contact":{"kind":"email","value":"mia@example.com"}}`，也可同时提交两项。省略字段保留原值。空对象、显式 `null` 和不支持的字段返回 `422`。

用户名原样保存并区分大小写，联系方式沿用上节的替换和验证规则。任一登录标识冲突时返回 `409`，本次更新整体回滚。成功返回更新后的账号资料，当前会话继续有效。老师入口所需的 `is_tutor` 仍由 `GET /me` 提供。

### 修改密码

`PUT /api/v1/auth/me/password` 接收 `current_password` 和 `new_password`。新密码须为 12–128 个字符。成功后撤销该账号的全部已有会话，清除当前 Cookie。前端收到 `204` 后清空登录状态并引导用户重新登录。

旧密码错误或新旧密码相同返回 `400`，没有设置过密码的旧短信账号返回 `409`，尝试过于频繁返回 `429`。两个修改接口均要求有效会话及同源提交，未登录返回 `401`，跨来源提交返回 `403`，字段校验失败返回 `422`。

### 退出登录

`POST /api/v1/auth/logout`

退出撤销当前 Cookie 对应的服务端会话，并清除该 Cookie。返回 `204 No Content`，跳过 JSON 解析。成功后可清空页面里的学员状态。

## 错误处理

| 状态码 | 常见原因 | 前端处理 |
| --- | --- | --- |
| `401` | 登录标识或密码错误，会话过期或不存在 | 登录表单显示统一错误。初始化 `/me` 返回该状态时展示访客界面。 |
| `403` | 写请求的 `Origin` 与后端识别的来源不同 | 检查反向代理的主机和协议转发。 |
| `409` | 用户名或联系方式已被占用 | 提示更换用户名或联系方式。当前响应未区分冲突字段。 |
| `422` | 缺字段、格式错误或长度超限 | 按 `detail[].loc` 定位字段，表单提示按网站当前语言展示。 |
| `429` | 请求超过限额 | 提示稍后重试，并在请求处理中禁用重复提交。 |
| `5xx` 或网络错误 | 服务或数据库暂时不可用 | 保留表单状态，展示可重试提示。 |

业务错误目前通常形如 `{"detail":"登录标识或密码错误"}`。校验错误是 `detail` 数组，每项包含 `loc`、`type` 和 `msg`，例如：

```json
{
  "detail": [
    {"loc": ["body", "contact"], "type": "missing", "msg": "Field required"}
  ]
}
```

当前限流窗口为 15 分钟。注册每来源 10 次，密码登录每来源 40 次，且每账号最多 8 次。未知账号按输入标识计数。响应目前没有固定的剩余等待秒数，前端显示「稍后重试」即可。

## 浏览器请求示例

```ts
type Contact = {kind: 'phone' | 'email'; value: string; verified: boolean};
type CurrentUser = {
  id: string;
  username?: string;
  email?: string;
  phone?: string;
  contact?: Contact;
};

type ValidationIssue = {
  loc: Array<string | number>;
  type: string;
  msg: string;
};

async function authRequest<T>(path: string, method = 'GET', body?: unknown): Promise<T | undefined> {
  const response = await fetch('/api/v1/auth' + path, {
    method,
    credentials: 'same-origin',
    cache: 'no-store',
    ...(body === undefined ? {} : {
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    }),
  });

  if (response.status === 204) return undefined;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail as string | ValidationIssue[] | undefined;
    throw Object.assign(new Error(typeof detail === 'string' ? detail : '认证请求失败'), {
      status: response.status,
      detail,
    });
  }
  return data as T;
}

const user = await authRequest<CurrentUser>('/password/login', 'POST', {
  identifier: 'learner@example.com',
  password: 'example-passphrase-2026',
});
```

## 联调验收

1. 用邮箱注册，确认返回 `201`、有学员 ID、联系方式为未验证。注册完成后请求 `/me`，确认 Cookie 已随请求发送。
2. 退出后确认返回 `204`，再查 `/me` 应返回 `401`。
3. 分别用原用户名和邮箱登录，确认返回同一个学员 ID。
4. 将联系方式换成手机号，用手机号与同一个密码重新登录，确认 ID 保持一致。
5. 检查重复账号、密码错误、格式错误和过期会话的页面反馈。

原短信接口 `POST /code` 和 `POST /login` 保留作后续接入。当前能实际发送短信的供应商尚未配置，网站首版对接的是上面的密码接口。


### 导师入口与申请状态

`GET /api/v1/auth/me` 返回 `is_tutor` 和 `tutor_application_status`。已绑定导师档案的账号直接进入排课工作台，包括没有申请记录的历史导师。最新申请状态为 `null`（未申请）、`pending`（审核中）、`withdrawn`（已撤回）、`rejected`（已驳回，两者均可修改重提）或 `approved`（已通过）。审核通过与档案绑定在同一事务提交。申请状态仅用于展示，导师权限以档案绑定为准。
