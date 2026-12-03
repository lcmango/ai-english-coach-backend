from fastapi import FastAPI

from app.config import get_settings

app = FastAPI(title=get_settings().app_name)


@app.get("/health", tags=["系统"])
def health() -> dict[str, str]:
    # 这里只检查 API 进程能否响应，数据库接入后可另加就绪检查。
    return {"status": "ok"}
