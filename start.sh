#!/usr/bin/env bash
set -e

# 从任意目录调用脚本时，都在项目根目录读取 .env 并加载应用。
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if [[ ! -f .venv/bin/activate || ! -x .venv/bin/python ]]; then
  echo '未找到可用的 .venv，请按 README.md 初始化开发环境。' >&2
  exit 1
fi

source .venv/bin/activate
# 让服务直接接收终端信号，按 Ctrl+C 即可停止。
exec python -m uvicorn app.main:app --reload --host 127.0.0.1 --port "${PORT:-8000}" "$@"
