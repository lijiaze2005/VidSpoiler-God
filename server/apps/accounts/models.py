"""账号与登录凭证。

手机号是账号本身（没有短信验证，所以不做「已验证」这种字段——不存在的状态不要建模）。
"""

from __future__ import annotations

import re
from typing import ClassVar

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

PHONE_PATTERN = r"^1[3-9]\d{9}$"
phone_validator = RegexValidator(re.compile(PHONE_PATTERN), "请输入 11 位大陆手机号")


def normalize_phone(raw: str) -> str:
    """用户常把号码从别处复制过来，带空格或连字符，先洗干净再校验。"""

    return re.sub(r"[\s\-]", "", raw or "")


class UserManager(BaseUserManager["User"]):
    use_in_migrations = True

    def _create_user(self, phone: str, password: str | None, **extra: object) -> User:
        if not phone:
            raise ValueError("手机号不能为空")
        user = self.model(phone=normalize_phone(phone), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, phone: str, password: str | None = None, **extra: object) -> User:
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(phone, password, **extra)

    def create_superuser(self, phone: str, password: str | None = None, **extra: object) -> User:
        extra.update(is_staff=True, is_superuser=True)
        return self._create_user(phone, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    phone = models.CharField(
        "手机号", max_length=11, unique=True, validators=[phone_validator]
    )
    nickname = models.CharField("昵称", max_length=40, blank=True)
    is_active = models.BooleanField("启用", default=True)
    is_staff = models.BooleanField("可登录后台", default=False)
    date_joined = models.DateTimeField("注册时间", default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        verbose_name = "用户"
        verbose_name_plural = "用户"

    def __str__(self) -> str:
        return self.nickname or self.phone


class AuthToken(models.Model):
    """登录凭证：库里只存哈希，明文只在签发那一刻返回给客户端。"""

    key_hash = models.CharField("凭证哈希", max_length=64, unique=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="tokens")
    created_at = models.DateTimeField("签发时间", auto_now_add=True)
    expires_at = models.DateTimeField("过期时间")
    last_seen_at = models.DateTimeField("最后使用", null=True, blank=True)
    revoked_at = models.DateTimeField("吊销时间", null=True, blank=True)
    device_label = models.CharField("设备", max_length=80, blank=True)

    class Meta:
        verbose_name = "登录凭证"
        verbose_name_plural = "登录凭证"
        ordering = ("-created_at",)
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["user", "expires_at"])
        ]

    def __str__(self) -> str:
        return f"{self.user.phone} · {self.created_at:%Y-%m-%d %H:%M}"

    @property
    def active(self) -> bool:
        return self.revoked_at is None and self.expires_at > timezone.now()

