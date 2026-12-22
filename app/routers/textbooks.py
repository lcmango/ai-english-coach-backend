from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, literal, select, union_all

from app.models.textbook import Listening, Textbook
from app.services.storage import signed
from app.routers.auth import Database, Token, check_origin, require_user
from app.services.textbooks import Identifier, Mode, submit

router = APIRouter(prefix="/api/v1/textbooks", tags=["教材"])


class SessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: Identifier


class Generate(SessionInput):
    mode: Mode | None = None


class Book(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    session_id: str
    title: str
    mode: Mode | None
    status: str
    stage: str
    progress: int
    pages: int | None
    download_url: str | None
    attachment_url: str | None = None
    created_at: datetime


class Page(BaseModel):
    items: list[Book]
    total: int


def owner(db, token, response):
    # 下载链接无需二次授权，不能被代理缓存或通过其他用户的 ID 获取。
    response.headers["Cache-Control"] = "private, no-store"
    user_id = require_user(db, token)
    db.commit()
    return user_id


def present(row: Textbook) -> Book:
    # 旧记录完成转存之前仍可用原链接。签名不落库，重新打开列表即可刷新。
    book = Book.model_validate(row)
    if row.object_key:
        book.download_url = signed(row.object_key)
        book.attachment_url = signed(row.object_key, pdf_title=row.title)
    elif row.status != "succeeded":
        book.download_url = None
    return book


def save(payload, request, response, db, token, *, importing):
    check_origin(request)
    user_id = owner(db, token, response)
    try:
        row = submit(db, user_id, payload.session_id, getattr(payload, "mode", None), importing=importing)
        return present(row) if row else None
    except ValidationError:
        raise HTTPException(502, "教材服务数据格式异常") from None


@router.post("", status_code=202, summary="提交或复用生成任务")
def generate(payload: Generate, request: Request, response: Response, db: Database, token: Token = None) -> Book:
    return save(payload, request, response, db, token, importing=False)


@router.post("/import", summary="校验并导入一个历史会话，绝不触发生成")
def import_history(payload: SessionInput, request: Request, response: Response, db: Database,
                   token: Token = None) -> Book | None:
    return save(payload, request, response, db, token, importing=True)


@router.get("", summary="分页获取本人教材")
def books(response: Response, db: Database, token: Token = None, page: int = Query(1, ge=1),
          page_size: int = Query(20, ge=1, le=50), session_id: Identifier | None = None,
          q: str = Query("", max_length=120, description="教材标题关键词，忽略英文大小写")) -> Page:
    criteria = [Textbook.user_id == owner(db, token, response)]
    if session_id:
        criteria.append(Textbook.session_id == session_id)
    # 先按账号和标题过滤，再统计、分页。输入的 % 和 _ 按普通字符匹配。
    if q.strip():
        criteria.append(Textbook.title.icontains(q.strip(), autoescape=True))
    total = db.scalar(select(func.count()).select_from(Textbook).where(*criteria))
    rows = db.scalars(select(Textbook).where(*criteria).order_by(Textbook.created_at.desc(), Textbook.id.desc())
                      .offset((page - 1) * page_size).limit(page_size))
    return Page(items=[present(row) for row in rows], total=total)


class DocumentItem(Book):
    type: Literal["documents"] = "documents"


class AudioItem(BaseModel):
    type: Literal["audio"] = "audio"
    ticket: UUID
    title: str | None
    status: Literal["pending", "running", "succeeded", "failed"]
    created_at: datetime


class LibraryPage(BaseModel):
    items: list[DocumentItem | AudioItem]
    total: int


# 静态路径必须先于 /{book_id} 注册，避免 library 被解析成 UUID。
@router.get("/library", summary="按标题和分类分页查询我的教材")
def library(response: Response, db: Database, token: Token = None,
            category: Literal["all", "documents", "audio"] = "all",
            page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1, le=50)] = 10,
            q: Annotated[str, Query(max_length=120)] = "") -> LibraryPage:
    user_id = owner(db, token, response)
    # 各分支独立限制账号和标题。听力只提取标题，原文、答案和音频地址不进入列表。
    sources = []
    for kind, model, title in (("documents", Textbook, Textbook.title),
                               ("audio", Listening, Listening.material["title"].as_string())):
        if category not in ("all", kind):
            continue
        source = select(literal(kind).label("kind"), model.id, model.created_at,
                        model.status, title.label("title")).where(model.user_id == user_id)
        if q.strip():
            source = source.where(title.icontains(q.strip(), autoescape=True))
        sources.append(source)

    # 先合并再分页。同一时间的记录按 ID 和类型固定顺序，包括两个表恰好同 ID 的情况。
    shelf = union_all(*sources).subquery()
    total = db.scalar(select(func.count()).select_from(shelf))
    rows = db.execute(select(shelf).order_by(shelf.c.created_at.desc(), shelf.c.id.desc(), shelf.c.kind)
                      .offset((page - 1) * page_size).limit(page_size)).all()
    # 只批量加载当前页的文档，复用已有预览、下载签名逻辑，避免逐行查询。
    ids = [r.id for r in rows if r.kind == "documents"]
    books = {b.id: b for b in db.scalars(select(Textbook).where(
        Textbook.user_id == user_id, Textbook.id.in_(ids)))} if ids else {}
    items = []
    for row in rows:
        if row.kind == "documents":
            if row.id in books:
                items.append(DocumentItem.model_validate(present(books[row.id])))
        else:
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            items.append(AudioItem(ticket=row.id, title=row.title, status=row.status,
                                   created_at=created.astimezone(timezone.utc)))
    return LibraryPage(items=items, total=total)


@router.get("/{book_id}", summary="查询本人教材详情及进度")
def detail(book_id: UUID, response: Response, db: Database, token: Token = None) -> Book:
    user_id = owner(db, token, response)
    row = db.scalar(select(Textbook).where(Textbook.id == book_id, Textbook.user_id == user_id))
    if not row:
        raise HTTPException(404, "找不到教材")
    return present(row)
