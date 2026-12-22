"""教材会话及听力练习。客户端只传业务参数，用户身份、外部路径和密钥由后端决定。"""
import hmac
import json
from datetime import datetime, timezone
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.models.textbook import Listening
from app.routers.auth import Database, Token, check_origin, require_user
from app.services.auth import now_utc
from app.services.storage import signed
from app.services.textbooks import Identifier, upstream

router = APIRouter(prefix="/api/v1", tags=["学习材料"])
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Requirements(BaseModel):
    # 仅转发文档列出的字段，不允许指定回调地址。
    audience: Text
    level: Text
    topic: Text
    goals: list[Text] = Field(min_length=1)
    key_points: list[Text]
    chapter_count: int = Field(ge=1, le=10)
    lesson_minutes: int = Field(gt=0)
    target_pages: int | None = Field(None, ge=2)
    language: Text
    style: Text
    figure_preference: Text
    include_exercises: bool
    proficiency: str | None = None
    purpose: str | None = None
    extra_notes: str | None = None


TRIAL_INSTRUCTIONS = {
    "zh": "你是英语试听顾问，用中文简短回答，只帮助学员了解试听、选择老师和预约。依次了解学习对象、水平和目标，每次只问一项，跳过已知信息。收齐后简要说明匹配理由，引导在下方选择老师和时间。只依据下一行资料推荐老师，不编造排期或预约结果。不要主动提供大纲、课堂示例，不推销或生成教材，不提 PDF、页数、生成时长或生成确认。若用户要求制作教材，简短引导回到试听。最后是学员消息。",
    "en": "You are an English trial lesson advisor. Reply briefly in English. Ask for learner, level and goal one at a time, skipping known details. Then briefly explain the match and guide the learner to choose a tutor and time below. Use only the tutor details on the next line. Never invent availability or booking results. Do not volunteer outlines or samples. Never offer or generate textbooks, mention PDFs, page counts, generation times or confirmation. Redirect textbook requests to trial lessons. The learner message follows."
}


class Conversation(BaseModel):
    action: Literal["create", "message", "history", "requirements"]
    id: Identifier | None = None
    trial: bool = False
    locale: str = "zh"
    context: list[str] = Field(default_factory=list)
    content: str = Field("", max_length=8000)
    fields: Requirements | None = None


# 沿用每分钟的游客上限。全局计数防止清除 Cookie 后反复创建会话。
_windows = {}
_lock = Lock()


def limit_guest(guest):
    minute = int(monotonic() // 60)
    with _lock:
        if _windows.get("minute") != minute:
            _windows.clear()
            _windows["minute"] = minute
        for key, limit in (("all", 240), (guest, 24)):
            _windows[key] = _windows.get(key, 0) + 1
            if _windows[key] > limit:
                raise HTTPException(429, "请求过于频繁")


def events(stream):
    # 按行转发 SSE，禁止等待整个模型回复结束后才返回。
    with stream:
        yield from stream


@router.post("/advisor")
def advisor(body: Conversation, request: Request, response: Response, db: Database, token: Token = None):
    check_origin(request)
    response.headers["Cache-Control"] = "private, no-store"
    trial = body.trial and body.action != "requirements"
    user = str(require_user(db, token)) if token or not trial else None
    db.commit()
    # 浏览器按公开请求路径发送 Cookie。仅对话接口需要游客凭据，正式生成仍须登录。
    secret = request.cookies.get("trial_advisor") if trial else None
    if not user and not secret and body.action == "create":
        secret = str(uuid4())
        response.set_cookie("trial_advisor", secret, path="/api/v1/advisor", max_age=604800,
                            secure=get_settings().auth_cookie_secure, httponly=True, samesite="strict")
    guest = "trial-" + sha256(secret.encode()).hexdigest() if secret else None
    if not user:
        if not guest:
            raise HTTPException(403)
        limit_guest(guest)
    if body.action == "create":
        return {"id": upstream("sessions", {"user_id": user or guest})["session_id"]}
    if not body.id:
        raise HTTPException(422)
    path = f"sessions/{body.id}"
    session = upstream(path)
    if not session.get("user_id") or session["user_id"] not in (user, guest):
        raise HTTPException(403)
    if body.action == "history":
        messages = [{"role": m["role"], "content": m["content"]} for m in session["messages"]
                    if m["role"] in ("user", "assistant")]
        return {"messages": messages, "estimate": session.get("estimate"),
                "requirements": session.get("requirements") if session["status"] == "ready" else None}
    if body.action == "requirements":
        if not body.fields:
            raise HTTPException(422)
        upstream(path + "/requirements", body.fields.model_dump(exclude_unset=True), method="PUT")
        return Response(status_code=204)
    if not body.content.strip():
        raise HTTPException(422)
    message = body.content
    if trial:
        # 固定前两行是顾问指令和资料，前端恢复历史时只展示后面的用户原话。
        context = json.dumps(body.context, ensure_ascii=False, separators=(",", ":"))
        if len(message) > 500 or len(context) > 6000:
            raise HTTPException(422)
        instruction = TRIAL_INSTRUCTIONS["en" if body.locale == "en" else "zh"]
        message = f"[trial-advisor-v1] {instruction}\n{context}\n{message}"
    stream = upstream(path + "/messages/stream", {"content": message}, stream=True)
    return StreamingResponse(events(stream), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


class AudioInput(BaseModel):
    content: Text = Field(max_length=10000)
    level: Literal["A1", "A2", "B1", "B2", "C1", "C2"]
    mode: Literal["verbatim", "create"]
    question_count: int = Field(ge=0, le=20)
    duration_minutes: float | None = None
    speaker_count: int | None = None


class Exercise(BaseModel):
    ticket: UUID | Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,128}\.[a-f0-9]{64}$")]
    answers: list[str] | None = None


class ListeningSummary(BaseModel):
    ticket: UUID
    title: str | None
    status: Literal["pending", "running", "succeeded", "failed"]
    created_at: datetime


class ListeningPage(BaseModel):
    items: list[ListeningSummary]
    total: int
    page: int
    page_size: int


@router.get("/listenings", summary="分页查询本人听力生成历史")
def listening_history(response: Response, db: Database, token: Token = None,
                      page: Annotated[int, Query(ge=1)] = 1,
                      page_size: Annotated[int, Query(ge=1, le=100)] = 10) -> ListeningPage:
    response.headers["Cache-Control"] = "private, no-store"
    # 总数和分页共用账号条件，避免通过 total 泄露其他用户的任务数量。
    owner = Listening.user_id == require_user(db, token)
    total = db.scalar(select(func.count()).select_from(Listening).where(owner))
    # 只从本地 JSON 提取标题，未生成时为 NULL。题目、答案和原文不进入列表查询结果。
    # 旧记录回填时间相同，用唯一 ID 固定同一时间内的顺序，避免跨页重复或遗漏。
    rows = db.execute(
        select(Listening.id, Listening.material["title"].as_string(), Listening.status, Listening.created_at)
        .where(owner)
        .order_by(Listening.created_at.desc(), Listening.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )
    items = []
    for ticket, title, status, created_at in rows:
        # PostgreSQL 按会话时区返回时间，SQLite 的 UTC 默认值则不带时区。接口统一输出 UTC。
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        items.append(ListeningSummary(ticket=ticket, title=title, status=status,
                                      created_at=created_at.astimezone(timezone.utc)))
    return ListeningPage(items=items, total=total, page=page, page_size=page_size)


@router.post("/listenings", status_code=202)
def create_audio(body: AudioInput, request: Request, db: Database, token: Token = None):
    check_origin(request)
    user = require_user(db, token)
    db.commit()
    data = body.model_dump(exclude={"duration_minutes", "speaker_count"})
    if body.mode == "create":
        if body.duration_minutes not in (0.5, 1, 1.5, 2, 3, 5, 10) or body.speaker_count not in range(1, 7):
            raise HTTPException(422)
        data.update(duration_minutes=body.duration_minutes, speaker_count=body.speaker_count)
    # 只在显式创建时调用付费接口。后续轮询、转存、判分均不重新生成。
    job = upstream("listenings", dict(data, user_id=str(user), language="English"))
    row = Listening(user_id=user, job_id=TypeAdapter(Identifier).validate_python(job["id"]), next_poll=now_utc())
    db.add(row)
    db.commit()
    return {"ticket": row.id}


@router.post("/listenings/result")
def result(body: Exercise, request: Request, response: Response, db: Database, token: Token = None):
    check_origin(request)
    response.headers["Cache-Control"] = "private, no-store"
    user = require_user(db, token)
    if isinstance(body.ticket, UUID):
        lookup = Listening.id == body.ticket
    else:
        # 兼容浏览器历史中的旧版 id.HMAC。校验账号签名后只认领已有任务，不发起生成。
        job_id, mac = body.ticket.split(".")
        key = get_settings().textbook_api_key
        message = json.dumps(["listening", str(user), job_id], separators=(",", ":")).encode()
        if not key or not hmac.compare_digest(mac, hmac.digest(key.get_secret_value().encode(), message, "sha256").hex()):
            raise HTTPException(404)
        db.execute(insert(Listening).values(user_id=user, job_id=job_id, next_poll=now_utc())
                   .on_conflict_do_nothing(index_elements=["job_id"]))
        db.commit()
        lookup = Listening.job_id == job_id
    row = db.scalar(select(Listening).where(lookup, Listening.user_id == user))
    if not row:
        raise HTTPException(404)
    data = row.material
    if row.status != "succeeded":
        if body.answers is not None:
            raise HTTPException(409)
        return {"status": row.status, "progress": data.get("progress") or 0, "stage": data.get("stage") or ""}
    questions = data.get("questions") or []
    if body.answers is None:
        # 答案和逐句原文只在交卷后返回。零题时 [] 代表交卷，不能按真假值判断。
        # 新旧记录都在回听时用当前标题签名。缺少标题也传空串，让存储层使用默认音频文件名。
        title = data.get("title") or ""
        # 两个链接指向同一个已授权的对象，浏览器直接从 S3 下载，无需后端转发音频。
        return {"status": row.status, "title": title,
                "audio": signed(row.object_key, audio_title=title),
                "audio_download": signed(row.object_key, audio_title=title, audio_download=True),
                "questions": [{"question": q["question"], "options": q["options"]} for q in questions]}
    answers = body.answers
    if len(answers) != len(questions) or any(len(a) != 1 or not 0 <= ord(a) - 65 < len(q["options"])
                                             for a, q in zip(answers, questions)):
        raise HTTPException(422)
    return {"score": sum(a == q["answer"] for a, q in zip(answers, questions)),
            "solutions": [{k: q[k] for k in ("answer", "explanation", "lines")} for q in questions],
            "transcript": data["transcript"],
            "lines": [{k: line.get(k) for k in ("speaker", "text", "start", "end")}
                      for line in (data.get("script") or {}).get("lines", [])]}
