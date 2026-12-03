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

## 手动启动本地数据库

启动 Docker 后，在另一个终端执行 `docker compose up -d db`。数据库默认监听本机 5433 端口，配置在 `.env` 中。基础 API 可以独立启动，`DATABASE_URL` 供后续接入数据库的模块使用。
