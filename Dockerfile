FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /srv/api

# 先安装依赖，修改业务代码时可以复用这一层。
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

# 发布时用同一镜像单独运行 Alembic，避免多个 API 实例同时迁移。
COPY alembic.ini ./
COPY alembic/ ./alembic/
COPY app/ ./app/

# API 只需读取代码，以非特权用户运行。
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
