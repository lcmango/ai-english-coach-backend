"""浏览器只访问同源 API，S3 写入和材料校验统一由后端负责，避免依赖桶的跨域上传规则。"""
import re
from contextlib import contextmanager
from tempfile import SpooledTemporaryFile
from uuid import UUID, uuid4

import av
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from PIL import Image
from pypdf import PdfReader

from app.config import get_settings
from app.schemas.tutor_application import FileKind, UploadedFile
from app.services import storage

TTL = 600
MIB = 1024 * 1024
LIMITS = {"avatar": 5 * MIB, "certificate": 10 * MIB, "video": 100 * MIB}
IMAGES = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
FORMATS = {
    "avatar": set(IMAGES),
    "certificate": {"image/jpeg", "image/png", "application/pdf"},
    "video": {"video/mp4", "video/quicktime"},
}


@contextmanager
def storage_errors():
    try:
        yield
    except (ClientError, BotoCoreError) as exc:
        if isinstance(exc, ClientError) and exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
            raise HTTPException(422, "上传文件不存在，请重新上传") from exc
        raise HTTPException(503, "文件存储暂不可用") from exc


async def receive(request: Request, user_id: UUID, kind: FileKind) -> UploadedFile:
    """单文件接口直接接收二进制，避免 JSON/Base64 膨胀和整段读取视频。"""
    mime = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    limit = LIMITS[kind]
    if mime not in FORMATS[kind]:
        raise HTTPException(422, "文件类型不符合要求")

    # Content-Length 可能缺失或不准确，以实际收到的字节数为准，超限立即停止。
    # 小文件留在内存，大于 4 MiB 自动转到临时磁盘，断开连接时也会关闭并清理。
    size = 0
    with SpooledTemporaryFile(max_size=4 * MIB) as file:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise HTTPException(422, "文件过大")
            if chunk:
                await run_in_threadpool(file.write, chunk)
        if not size:
            raise HTTPException(422, "不能上传空文件")
        # 媒体解析和 boto3 均为同步操作，放在线程池中避免阻塞其他请求。
        return await run_in_threadpool(store_verified, file, user_id, kind, mime)


def store_verified(file, user_id: UUID, kind: FileKind, mime: str) -> UploadedFile:
    file.seek(0)
    validate_content(file, mime)
    # 新目录与旧直传凭证隔离。只有校验通过的字节才能进入此目录，忽略客户端文件名。
    key = f"staging/verified/{user_id}/{kind}/{uuid4().hex}"
    file.seek(0)
    with storage_errors():
        storage.client().put_object(Bucket=get_settings().aws_s3_bucket, Key=key, Body=file, ContentType=mime)
    return UploadedFile(key=key)


def preview(key: str | None) -> str | None:
    if key:
        with storage_errors():
            return storage.signed(key, expires_in=TTL)
    return None


def validate_content(file, mime: str):
    # 文件名和浏览器声明的 MIME 均不能证明文件内容。视频限制为本地 MOV/MP4 容器。
    try:
        if mime in IMAGES:
            with Image.open(file, formats=[IMAGES[mime]]) as image:
                if image.width * image.height > 25_000_000:
                    raise ValueError
                image.load()
        elif mime == "application/pdf":
            if not PdfReader(file, strict=True).pages:
                raise ValueError
        else:
            with av.open(file, format="mov", options={"enable_drefs": "0"}) as media:
                stream = media.streams.video[0]
                if not stream.duration or not 30 <= stream.duration * stream.time_base <= 120:
                    raise ValueError
                if stream.width * stream.height > 4096 * 2160:
                    raise ValueError
                next(media.decode(stream))
    except Exception as exc:
        raise HTTPException(422, "文件内容无效，介绍视频须为 30～120 秒") from exc


def validate_key(user_id: UUID, kind: FileKind, key: str, reusable: list[str]) -> None:
    # 正式键只能复用最近一次驳回或撤回的同类附件。新上传必须属于本人且用途一致，
    # 旧版浏览器直传的 staging 键未经后端校验，不能直接归档。
    if key in reusable:
        return
    if not re.fullmatch(rf"staging/verified/{user_id}/{kind}/[0-9a-f]{{32}}", key):
        raise HTTPException(422, "文件不属于当前用户、用途不符或已过期，请重新上传")


def archive(user_id: UUID, kind: FileKind, key: str, reusable: list[str]) -> str:
    validate_key(user_id, kind, key, reusable)
    if key in reusable:
        return key
    bucket = get_settings().aws_s3_bucket
    target = f"tutor-applications/{user_id}/{kind}/{uuid4().hex}"
    # 同桶复制不再下载、上传整段视频。申请只引用正式键，清理临时目录不影响审核。
    with storage_errors():
        storage.client().copy_object(Bucket=bucket, Key=target, CopySource={"Bucket": bucket, "Key": key})
    return target
