import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.routers.admin_auth import router as admin_auth_router
from app.routers.admin_bookings import router as admin_bookings_router
from app.routers.admin_students import router as admin_students_router
from app.routers.admin_tutors import router as admin_tutors_router
from app.routers.auth import router as auth_router
from app.routers.lesson import router as lesson_router
from app.routers.materials import router as materials_router
from app.routers.packages import router as packages_router
from app.routers.payment import router as payment_router
from app.routers.textbooks import router as textbooks_router
from app.routers.trial import router as trial_router
from app.routers.tutor import router as tutor_router
from app.routers import tutor_applications

from app.models.textbook import Listening, Textbook
from app.services.payment import refund_loop
from app.services.textbooks import poll_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    workers = []
    if settings.pay_key:
        workers.append(asyncio.create_task(refund_loop(settings)))
    if settings.textbook_api_key and settings.textbook_api_base_url:
        workers.extend(asyncio.create_task(poll_loop(model)) for model in (Textbook, Listening))
    try:
        yield
    finally:
        for worker in workers:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


app = FastAPI(title=get_settings().app_name, lifespan=lifespan)
app.include_router(auth_router)
app.include_router(admin_auth_router)
app.include_router(admin_bookings_router)
app.include_router(admin_students_router)
app.include_router(admin_tutors_router)
app.include_router(tutor_router)
app.include_router(tutor_applications.router)
app.include_router(tutor_applications.admin)
app.include_router(textbooks_router)
app.include_router(trial_router)
app.include_router(lesson_router)
app.include_router(materials_router)
app.include_router(packages_router)
app.include_router(payment_router)


@app.get("/health", tags=["系统"])
def health() -> dict[str, str]:
    # 这里只检查 API 进程能否响应，数据库接入后可另加就绪检查。
    return {"status": "ok"}

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if not request.url.path.startswith(("/api/v1/auth/", "/api/v1/admin/auth/",
                                         "/api/v1/tutor-applications", "/api/v1/admin/tutor-applications")):
        return await request_validation_exception_handler(request, error)
    # 认证校验失败时不回显请求内容，避免密码、验证码和联系方式出现在响应里。
    details = [{key: item[key] for key in ("loc", "type", "msg")} for item in error.errors()]
    return JSONResponse({"detail": details}, status_code=422, headers={"Cache-Control": "no-store"})
