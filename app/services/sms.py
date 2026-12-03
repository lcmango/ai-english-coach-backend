from app.config import Settings


def deliver_code(settings: Settings, phone: str, code: str) -> str:
    # 开发模式把验证码交给本地调用者，正式短信供应商接入后替换此边界。
    if not settings.auth_dev_mode:
        raise RuntimeError("SMS provider is not configured")
    return code
