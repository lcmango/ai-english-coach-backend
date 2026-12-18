import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from uuid import UUID, uuid5

from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_engine
from app.models.textbook import Listening, Textbook
from app.services.storage import NoRedirect, archive
from app.services.auth import now_utc

logger = logging.getLogger(__name__)
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")]
Mode = Literal["html", "image_pages"]


class RemoteJob(BaseModel):
    id: Identifier
    session_id: Identifier
    status: Literal["pending", "running", "succeeded", "failed"]
    created_at: datetime
    mode: Mode | None = None
    title: str | None = None
    stage: str | None = None
    progress: int = Field(default=0, ge=0, le=100)
    pages: int | None = None
    download_url: str | None = None


def upstream(path: str, body: dict | None = None, *, method=None, stream=False):
    config = get_settings()
    key = config.textbook_api_key
    base = config.textbook_api_base_url.rstrip("/")
    if not key or not key.get_secret_value() or not base.startswith("https://"):
        raise HTTPException(503, "教材服务尚未配置")
    request = Request(
        f"{base}/v1/{path}", method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"X-API-Key": key.get_secret_value(), "Content-Type": "application/json"},
    )
    try:
        response = build_opener(NoRedirect).open(request, timeout=135 if stream else 12)
        if stream:
            return response
        with response:
            return None if method == "PUT" else json.load(response)
    except HTTPError as error:
        status = error.code if error.code in (400, 404, 409, 422, 429) else 502
        raise HTTPException(status, "教材服务拒绝请求") from None
    except (OSError, ValueError):
        raise HTTPException(502, "教材服务暂不可用") from None


def history(session_id: str) -> list[RemoteJob]:
    jobs = TypeAdapter(list[RemoteJob]).validate_python(upstream(f"sessions/{session_id}/textbooks"))
    if any(job.session_id != session_id for job in jobs):
        raise HTTPException(502, "教材会话不匹配")
    return jobs


def apply_job(row: Textbook, job: RemoteJob) -> None:
    if row.session_id != job.session_id or (row.job_id and row.job_id != job.id):
        raise HTTPException(502, "教材任务不匹配")
    if job.status == "succeeded" and not job.download_url:
        raise HTTPException(502, "教材缺少下载地址")
    row.job_id = job.id
    row.title = job.title or row.title
    row.mode = job.mode or row.mode
    row.status, row.stage, row.progress = job.status, job.stage or "", job.progress
    row.pages = job.pages
    row.download_url = job.download_url if job.status == "succeeded" else None
    row.next_poll = now_utc() + timedelta(seconds=4) if job.status in ("pending", "running") else None
    if row.download_url:
        # 导入历史记录时也只入队，避免在数据库事务中批量下载 PDF。
        row.status, row.stage, row.next_poll = "running", "正在保存 PDF", now_utc()
    # 上游无时区的时间戳按 UTC 解释，旧记录按真实生成时间排序。
    row.created_at = job.created_at if job.created_at.tzinfo else job.created_at.replace(tzinfo=timezone.utc)


def latest(db: Session, owner: UUID, session_id: str):
    return db.scalar(select(Textbook).where(
        Textbook.user_id == owner, Textbook.session_id == session_id,
    ).order_by(Textbook.created_at.desc(), Textbook.id.desc()).limit(1))


def submit(db: Session, owner: UUID, session_id: str, mode: Mode | None, *, importing: bool) -> Textbook | None:
    # 客户端只能提供会话号。标题、用户归属、下载地址一律向上游核实。
    path = f"sessions/{session_id}"
    session = upstream(path)
    if not isinstance(session, dict) or session.get("user_id") != str(owner):
        raise HTTPException(404, "找不到教材会话")
    requirements = session.get("requirements") or {}
    title = requirements.get("topic") or "Popcorn"
    jobs = history(session_id)
    existing = latest(db, owner, session_id)
    if existing and existing.job_id is None:
        # 未确认的提交由轮询器认领，导入不得抢先插入同一个外部任务。
        return existing
    for job in jobs:
        row = Textbook(user_id=owner, session_id=session_id, title=title)
        apply_job(row, job)
        values = {col.name: getattr(row, col.name) for col in Textbook.__table__.columns if col.name != "id"}
        db.execute(insert(Textbook).values(**values).on_conflict_do_nothing(index_elements=["job_id"]))
    db.commit()
    existing = latest(db, owner, session_id)
    if importing or (existing and existing.status != "failed"):
        return existing
    if session.get("status") != "ready":
        raise HTTPException(409, "请先确认教材需求")

    # 同一会话、同一次失败后的重试共用主键。只有成功插入占位行的请求能调用付费 POST。
    previous = jobs[0].id if jobs else None
    local_id = uuid5(owner, f"{session_id}:{previous or ''}")
    inserted = db.scalar(insert(Textbook).values(
        id=local_id, user_id=owner, session_id=session_id, previous_job=previous, title=title,
        mode=mode, status="pending", created_at=now_utc(), next_poll=now_utc() + timedelta(seconds=30),
    ).on_conflict_do_nothing().returning(Textbook.id))
    db.commit()
    row = db.get(Textbook, local_id)
    if not inserted:
        return row
    body = {k: v for k, v in {"mode": mode, "target_pages": requirements.get("target_pages")}.items() if v is not None}
    try:
        job = RemoteJob.model_validate(upstream(path + "/textbooks", body))
        apply_job(row, job)
    except HTTPException as error:
        if error.status_code in (400, 404, 409, 422, 429):
            # 明确未受理才能释放占位。超时或 5xx 保留记录，只读核对，禁止自动重发。
            db.delete(row)
            db.commit()
            raise
        return row
    except ValidationError:
        return row
    db.commit()
    return row


def update_material(row):
    if isinstance(row, Textbook):
        if not row.download_url:
            if row.job_id:
                job = RemoteJob.model_validate(upstream(f"jobs/{row.job_id}"))
            else:
                # 提交超时时只查历史，绝不重新发送付费请求。
                jobs = history(row.session_id)
                if not jobs or jobs[0].id == row.previous_job:
                    row.next_poll = now_utc() + timedelta(seconds=30)
                    return
                job = jobs[0]
            apply_job(row, job)
        if row.download_url:
            key = f"textbooks/{row.user_id}/{row.id}.pdf"
            archive(row.download_url, key)
            row.object_key, row.download_url = key, None
            row.status, row.stage, row.progress, row.next_poll = "succeeded", "", 100, None
        return

    data = upstream(f"listenings/{row.job_id}")
    status = data["status"]
    if data["id"] != row.job_id or status not in ("pending", "running", "failed", "succeeded"):
        raise ValueError("听力任务不匹配")
    if status == "succeeded":
        key = f"audio/listenings/{row.user_id}/{row.id}.mp3"
        archive(data["audio_url"], key)
        row.object_key = key
        # 保留本地判分依据，后续查询无需依赖外部任务的有效期。
        row.material = {k: data.get(k) for k in ("title", "questions", "script", "transcript")}
    else:
        row.material = {k: data.get(k) for k in ("progress", "stage")}
    row.status = status
    row.next_poll = now_utc() + timedelta(seconds=4) if status in ("pending", "running") else None


def poll_one(model) -> bool:
    with Session(get_engine(), expire_on_commit=False) as db:
        row = db.scalar(select(model).where(model.next_poll <= now_utc())
                        .order_by(model.next_poll).limit(1).with_for_update(skip_locked=True))
        if not row:
            return False
        # 领取任务后立即释放行锁。进程中断或 S3 暂时不可用时，租约到期自动重试。
        row.next_poll = now_utc() + timedelta(minutes=3)
        db.commit()
        try:
            update_material(row)
            db.commit()
        except Exception as exc:
            db.rollback()
            # 异常原文可能含下载地址或签名参数。
            logger.warning("%s 同步失败，将重试 (%s)", model.__name__, type(exc).__name__)
        return True


async def poll_loop(model=Textbook):
    while True:
        try:
            if await asyncio.to_thread(poll_one, model):
                continue
        except Exception:
            logger.exception("材料轮询暂不可用")
            await asyncio.sleep(15)
        await asyncio.sleep(2)
