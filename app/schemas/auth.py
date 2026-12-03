import re
from uuid import UUID

from typing import Literal

from pydantic import AliasChoices, BaseModel, EmailStr, Field, SecretStr, TypeAdapter, field_validator, model_validator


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


class Register(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-z0-9_]+$")
    password: SecretStr = Field(min_length=12, max_length=128)
    contact: ContactInput

    @field_validator("username", mode="before")
    @classmethod
    def normalize_username(cls, value):
        if not isinstance(value, str):
            return value
        value = value.strip().lower()
        # 避免用户名和省略 +86 的手机号共享同一个登录标识。
        if re.fullmatch(r"1[3-9][0-9]{9}", value):
            raise ValueError("用户名不能使用手机号格式")
        return value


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
