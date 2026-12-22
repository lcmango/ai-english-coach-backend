"""只归档外部生成服务的成品。数据库保存对象键，签名链接仅在响应时生成。"""
import re
from functools import lru_cache
from tempfile import SpooledTemporaryFile
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

import boto3
from botocore.config import Config
from fastapi import HTTPException

from app.config import get_settings


class NoRedirect(HTTPRedirectHandler):
    # 同时保护 API 密钥和文件下载，禁止上游把后端引向其他主机。
    def redirect_request(self, *args, **kwargs):
        return None


@lru_cache
def client():
    cfg = get_settings()
    if not cfg.aws_region or not cfg.aws_s3_bucket:
        raise HTTPException(503, "文件存储尚未配置")
    return boto3.client(
        "s3", region_name=cfg.aws_region,
        # 签名绑定 Host。直接使用桶所在区域，避免全局端点重定向后签名失效。
        endpoint_url=f"https://s3.{cfg.aws_region}.amazonaws.com",
        aws_access_key_id=cfg.aws_access_key_id.get_secret_value() if cfg.aws_access_key_id else None,
        aws_secret_access_key=cfg.aws_secret_access_key.get_secret_value() if cfg.aws_secret_access_key else None,
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}, connect_timeout=5, read_timeout=30, retries={"max_attempts": 2}),
    )


def archive(url: str, key: str):
    # URL 来自任务结果，仍须校验来源。下载公开成品时不携带 API Key。
    source = urlsplit(url or "")
    if source.scheme != "https" or source.netloc != urlsplit(get_settings().textbook_api_base_url).netloc:
        raise ValueError("文件来源异常")
    pdf = key.endswith(".pdf")
    # 大文件落临时盘，完整接收后再上传。重试使用同一个对象键，不再提交生成任务。
    with build_opener(NoRedirect).open(url, timeout=30) as response, SpooledTemporaryFile(8 << 20) as file:
        while chunk := response.read(1024 * 1024):
            file.write(chunk)
        size = file.tell()
        if not size or size != int(response.headers.get("Content-Length", size)):
            raise ValueError("文件下载不完整")
        file.seek(0)
        header = file.read(5)
        if not (header == b"%PDF-" if pdf else header.startswith((b"ID3", b"\xff"))):
            raise ValueError("文件格式异常")
        file.seek(0)
        client().upload_fileobj(file, get_settings().aws_s3_bucket, key,
                                ExtraArgs={"ContentType": "application/pdf" if pdf else "audio/mpeg"})


def _filename(title: str, extension: str, fallback: str) -> str:
    # 标题来自外部服务。清除路径分隔符、控制字符和双向文本控制符，统一追加指定后缀。
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]+', " ", title)
    name = " ".join(name.split()).strip(" .")
    name = re.sub(rf"(?i)(?:\.{extension})+$", "", name)
    # 按 UTF-8 字节截断，给扩展名和浏览器重名序号留空间，不切断中文字符。
    name = name.encode("utf-8")[:200].decode("utf-8", errors="ignore").strip(" .") or fallback
    if re.match(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)", name):
        name = "_" + name
    return f"{name}.{extension}"


def pdf_filename(title: str) -> str:
    return _filename(title, "pdf", "教材")


def signed(key: str, *, pdf_title: str | None = None, audio_title: str | None = None,
           audio_download: bool = False, expires_in: int = 3600) -> str:
    params = {"Bucket": get_settings().aws_s3_bucket, "Key": key}
    # 只覆盖本次请求的响应头，不改对象键和存储元数据。教材预览不传标题，沿用原响应头。
    if pdf_title is not None:
        # filename* 使用 UTF-8 百分号编码；SDK 会另做 URL 签名编码，签名后不可再拼参数。
        filename = quote(pdf_filename(pdf_title), safe="")
        params["ResponseContentDisposition"] = f"""attachment; filename="textbook.pdf"; filename*=UTF-8''{filename}"""
    elif audio_title is not None:
        # 响应头参与 S3 签名，播放和下载必须分别签发，不能在客户端替换 inline。
        disposition = "attachment" if audio_download else "inline"
        # filename 供旧客户端使用，仅放 ASCII；filename* 保留完整中文标题和空格。
        name = _filename(audio_title, "mp3", "Listening")
        fallback = name if name.isascii() else "Listening.mp3"
        encoded = quote(name, safe="")
        params["ResponseContentDisposition"] = f"""{disposition}; filename="{fallback}"; filename*=UTF-8''{encoded}"""
    return client().generate_presigned_url("get_object", Params=params, ExpiresIn=expires_in)
