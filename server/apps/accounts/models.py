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

# 忘记密码走「联系管理员」这条路，管理员重置后的初始密码是固定的：
# 用户登录页上就写着它，管理员不必再想一个临时密码抄给用户。
DEFAULT_RESET_PASSWORD = "12345678"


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


class QuotaMode(models.TextChoices):
    """账号的开放方式：付费门先按额度模拟，以后接支付时只换来源，不改这套口径。"""

    NONE = "none", "未开放"
    LIMITED = "limited", "有限开放"
    UNLIMITED = "unlimited", "无限开放"


class ResetState(models.TextChoices):
    """忘记密码这条线的进度：没申请 / 等管理员 / 管理员已重置。"""

    NONE = "none", "未申请"
    REQUESTED = "requested", "等待管理员重置"
    DONE = "done", "管理员已重置"


class User(AbstractBaseUser, PermissionsMixin):
    phone = models.CharField(
        "手机号", max_length=11, unique=True, validators=[phone_validator]
    )
    nickname = models.CharField("昵称", max_length=40, blank=True)
    is_active = models.BooleanField("启用", default=True)
    is_staff = models.BooleanField("可登录后台", default=False)
    date_joined = models.DateTimeField("注册时间", default=timezone.now)
    # 付费门：按账号发额度（不是按设备）。新账号默认未开放，由管理员在后台开。
    quota_mode = models.CharField(
        "开放方式", max_length=16, choices=QuotaMode.choices, default=QuotaMode.NONE
    )
    quota_minutes = models.PositiveIntegerField("额度（分钟）", default=0)
    used_minutes = models.FloatField("已用（分钟）", default=0.0)
    # 忘记密码：用户在登录页提交申请 → 管理员重置成初始密码 → 用户自己改成新密码后清回 none
    reset_state = models.CharField(
        "重置申请", max_length=16, choices=ResetState.choices, default=ResetState.NONE
    )
    reset_requested_at = models.DateTimeField("申请时间", null=True, blank=True)

    objects = UserManager()

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        verbose_name = "用户"
        verbose_name_plural = "用户"

    def __str__(self) -> str:
        return self.nickname or self.phone

    @property
    def unlimited(self) -> bool:
        """无限开放的账号；管理员账号一律放行——不然升级完你自己先被门关在外面。"""

        return self.is_staff or self.is_superuser or self.quota_mode == QuotaMode.UNLIMITED

    @property
    def remaining_minutes(self) -> float | None:
        """剩余分钟；None 表示没有上限。"""

        if self.unlimited:
            return None
        if self.quota_mode != QuotaMode.LIMITED:
            return 0.0
        return max(self.quota_minutes - self.used_minutes, 0.0)

    @property
    def effective_mode(self) -> str:
        """对外报的口径：管理员的 none 也按 unlimited 说，免得界面自相矛盾。"""

        return QuotaMode.UNLIMITED if self.unlimited else self.quota_mode

    def can_transcribe(self, estimated_seconds: float) -> tuple[bool, str]:
        """能不能跑这次转写。先按预计时长拦，跑完再按实际时长结算。"""

        if self.unlimited:
            return True, ""
        if self.quota_mode != QuotaMode.LIMITED:
            return False, "这个账号还没开通转写额度，请联系管理员开通"
        needed = estimated_seconds / 60
        left = self.remaining_minutes or 0.0
        if left < needed:
            return False, f"额度不够：这次预计要 {needed:.1f} 分钟，还剩 {left:.1f} 分钟"
        return True, ""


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

