import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AliasChoices, BaseModel, ConfigDict, EmailStr, Field, SecretStr, TypeAdapter, field_validator, model_validator

from app.schemas.tutor_application import Status as ApplicationStatus


class PhoneRequest(BaseModel):
    phone: str = Field(max_length=24)

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str) -> str:
        # 统一保存国际格式，常见的中国大陆 11 位手机号可省略 +86。
        value = value.strip().replace(" ", "").replace("-", "")
        if re.fullmatch(r"1[3-9][0-9]{9}", value):
            value = "+86" + value
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
            raise ValueError("请输入带国家区号的手机号")
        return value


class CodeLogin(PhoneRequest):
    code: str = Field(pattern=r"^[0-9]{6}$", min_length=6, max_length=6)


class CodeSent(BaseModel):
    expires_in: int
    resend_after: int
    dev_code: str | None = None



class ContactInput(BaseModel):
    kind: Literal["phone", "email"]
    value: str = Field(min_length=1, max_length=254)

    @model_validator(mode="after")
    def normalize_contact(self):
        if self.kind == "phone":
            self.value = PhoneRequest(phone=self.value).phone
        else:
            self.value = TypeAdapter(EmailStr).validate_python(self.value).lower()
        return self


class ContactOutput(ContactInput):
    verified: bool


def validate_username(value: str) -> str:
    # 避免用户名和省略 +86 的手机号共享同一个登录标识。
    if re.fullmatch(r"1[3-9][0-9]{9}", value):
        raise ValueError("用户名不能使用手机号格式")
    return value


Username = Annotated[str, Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$"),
                     AfterValidator(validate_username)]


class Register(BaseModel):
    username: Username
    password: SecretStr = Field(min_length=12, max_length=128)
    contact: ContactInput


class ProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username | None = None
    contact: ContactInput | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        # 省略字段表示保留原值。当前资料接口不支持用 null 清空字段。
        if not self.model_fields_set or any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("请提供至少一个资料字段，且字段值不能为空")
        return self


class PasswordChange(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=128)


class PasswordLogin(BaseModel):
    # 兼容原客户端的 username 字段，新客户端统一传 identifier。
    identifier: str = Field(min_length=1, max_length=254, validation_alias=AliasChoices("identifier", "username"))
    password: SecretStr = Field(min_length=1, max_length=128)


class CurrentUser(BaseModel):
    id: UUID
    phone: str | None = None
    email: str | None = None
    username: str | None = None
    contact: ContactOutput | None = None


class SessionUser(CurrentUser):
    """仅 /auth/me 返回身份及申请状态，登录和资料更新响应保持不变。"""

    is_tutor: bool = Field(description="是否已绑定导师档案，独立于申请历史")
    tutor_application_status: ApplicationStatus | None = Field(
        description="最新一次入驻申请状态，未提交过申请时为 null",
    )
