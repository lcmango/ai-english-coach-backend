# Popcorn后端

Python 3.11 和 FastAPI。以下命令在后端项目根目录执行。

## 启动 API

```sh
cp -n .env.example .env
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./start.sh
```

首次初始化完成后，直接运行 `./start.sh` 即可。若 8000 已被占用，可用 `PORT=8001 ./start.sh` 指定其他端口。

默认端口下，打开 http://127.0.0.1:8000/docs 查看接口文档。访问 http://127.0.0.1:8000/health 应返回 `{"status":"ok"}`。

## tar 包部署与远程 PostgreSQL

将 `deploy-backend.sh` 和 `popcorn-backend.tar` 放在服务器同一目录。首次执行 `sudo bash deploy-backend.sh init`，按提示粘贴完整 PostgreSQL URL。脚本在服务器生成 `backend.env`（root 所有，权限 600），其中包含连接串和随机认证密钥。修改配置可使用 `sudoedit backend.env`。

执行 `sudo bash deploy-backend.sh deploy` 加载镜像，并在切换容器前只读检查数据库连接及老师表。新库需先单独执行 Alembic 迁移。配置更新后也需执行 deploy。前端通过共享网络 `popcorn-web` 代理请求，部署后可用 `curl -i http://127.0.0.1/api/v1/tutors` 验证。

## Docker Compose 单机部署

首次部署时复制 `.env.example` 为 `.env`，替换示例数据库密码并单独生成 `AUTH_CODE_SECRET`。可分别运行一次 `openssl rand -hex 32`。同步更新本地工具使用的 `DATABASE_URL`。容器默认从 `POSTGRES_*` 拼接连接串，使用 `db:5432`。

确认目标数据库并备份已有数据后，在项目根目录依次执行，任一步失败先停止排查。

```sh
docker network inspect popcorn-web >/dev/null 2>&1 || docker network create popcorn-web
docker compose build api
docker compose up -d --wait db
docker compose run --rm --no-deps api alembic upgrade head
docker compose up -d --wait api
```

前端容器也需加入 `popcorn-web`，通过 `http://popcorn-backend:8000` 转发 API、`/docs` 和 `/openapi.json`。仅前端发布 HTTP 80，访问 `http://服务器公网IP/docs`。容器启用了 Secure Cookie，登录会话需要 HTTPS。

## 手动启动本地数据库

启动 Docker 后，在另一个终端执行 `docker compose up -d db`。数据库默认监听本机 5433 端口，配置在 `.env` 中。基础 API 可以独立启动，`DATABASE_URL` 用于学员认证和数据库迁移。

## 学员认证

先确认 `.env` 指向允许迁移的数据库，再执行 `.venv/bin/alembic upgrade head`。
本机联调可设置 `AUTH_DEV_MODE=true`、`AUTH_COOKIE_SECURE=false`，
并为 `AUTH_CODE_SECRET` 设置单独生成的随机密钥，至少 32 字节。启动后从本机访问。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/v1/auth/code` | 接收 `phone`，本机开发模式返回 `dev_code` |
| POST | `/api/v1/auth/login` | 接收 `phone` 和 `code`，首次登录自动注册并设置会话 Cookie |
| GET | `/api/v1/auth/me` | 通过 Cookie 查询当前学员 |
| POST | `/api/v1/auth/logout` | 撤销当前会话并清除 Cookie |

短信供应商待接入。浏览器使用同源代理调用 API，正式环境启用安全 Cookie。

### 用户名和密码

执行 `.venv/bin/python -m pip install -r requirements.txt` 更新依赖，再对允许迁移的数据库运行 `.venv/bin/alembic upgrade head`。

- `POST /api/v1/auth/register` 接收 `username`、`password` 和必填的 `contact`（邮箱或手机号二选一）。用户名为 3 至 32 位字母、数字或下划线，密码至少 12 位。注册成功后自动登录。
- `POST /api/v1/auth/password/login` 接收 `identifier` 和 `password`。`identifier` 可用用户名、邮箱或手机号，沿用现有会话 Cookie。本地通过 HTTP 联调时设置 `AUTH_COOKIE_SECURE=false`。
- `PUT /api/v1/auth/me/contact` 需要登录，接收 `{"kind":"email","value":"student@example.com"}`，也支持 `"kind":"phone"`。新联系方式显示为未验证，供后续人工联系。
- `GET /api/v1/auth/me` 返回当前账号的用户名、邮箱或手机号，以及联系方式验证状态。退出仍使用 `POST /api/v1/auth/logout`。

密码登录无需短信或邮件服务。原短信接口保留给后续接入。网站表单和试听确认时的联系方式采集需要接入上述接口。

学员资料直接存入 `users`。迁移 `0003_simplify_users` 保留原学员 ID、哈希与已有会话，`0004_drop_empty_legacy_tables` 在确认旧凭据表和联系方式表为空后清理它们。

前端联调参见 [学员认证 API 文档](docs/API_student-auth.md)。

## 老师与试听预约

老师列表、可约时段、创建预约和回执查询参见 [试听预约 API 文档](docs/API_trial-bookings.md)。文档也说明了老师、排期和上课链接的录入规则。

## 运营后台登录

先在目标数据库执行 `.venv/bin/alembic upgrade head`。为运营人员准备一个已有密码的账号，用账号 UUID 授予或撤销后台权限：

```sh
.venv/bin/python -m app.admin_access grant --user-id "$USER_ID"
.venv/bin/python -m app.admin_access revoke --user-id "$USER_ID"
```

管理前端通过同源代理调用以下接口。代理保留浏览器使用的域名和协议，正式环境启用 HTTPS 和安全 Cookie。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/v1/admin/auth/login` | 提交 `identifier` 和 `password`，成功返回 `id`、`username` 和 `role`，并设置后台 Cookie。无后台权限返回 403 |
| GET | `/api/v1/admin/auth/me` | 查询当前后台身份。管理员的 `role` 为 `admin`，无有效后台会话返回 401 |
| POST | `/api/v1/admin/auth/logout` | 撤销当前后台会话，返回 204 |

后台 Cookie 有效期为 8 小时。撤销后台权限会删除该账号的全部后台会话。新增管理接口使用 `CurrentAdmin` 依赖校验权限，带写操作的浏览器请求同时使用 `check_origin` 校验来源。
