"""凭证的签发、校验与吊销。"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import AuthToken, User

TOKEN_BYTES = 32
# 同一台设备每分钟都在干活，没必要每来一个请求就写一次库
LAST_SEEN_REFRESH = timedelta(hours=1)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_token(
    user: User,
    *,
    device_label: str = "",
    ttl_days: int | None = None,
) -> tuple[str, AuthToken]:
    """签发一张凭证，并把明文返回给调用方（之后再也拿不到了）。"""

    raw = secrets.token_urlsafe(TOKEN_BYTES)
    token = AuthToken.objects.create(
        key_hash=hash_token(raw),
        user=user,
        expires_at=timezone.now()
        + timedelta(days=ttl_days or settings.TOKEN_TTL_DAYS),
        device_label=device_label[:80],
    )
    # 先建后裁：裁完留下的张数才是上限，反过来会永远多留一张
    _trim_tokens(user, keep=token)
    return raw, token


def authenticate_token(raw: str) -> AuthToken | None:
    if not raw:
        return None
    token = (
        AuthToken.objects.select_related("user")
        .filter(key_hash=hash_token(raw))
        .first()
    )
    if token is None or not token.active or not token.user.is_active:
        return None
    now = timezone.now()
    if token.last_seen_at is None or now - token.last_seen_at > LAST_SEEN_REFRESH:
        AuthToken.objects.filter(pk=token.pk).update(last_seen_at=now)
        token.last_seen_at = now
    return token


def revoke_token(token: AuthToken) -> None:
    if token.revoked_at is None:
        token.revoked_at = timezone.now()
        token.save(update_fields=["revoked_at"])


def revoke_all(user: User) -> int:
    return AuthToken.objects.filter(user=user, revoked_at__isnull=True).update(
        revoked_at=timezone.now()
    )


def revoke_others(user: User, *, keep: AuthToken | None) -> int:
    queryset = AuthToken.objects.filter(user=user, revoked_at__isnull=True)
    if keep is not None:
        queryset = queryset.exclude(pk=keep.pk)
    return queryset.update(revoked_at=timezone.now())


def _trim_tokens(user: User, *, keep: AuthToken) -> None:
    """同一账号的有效凭证只保留最近若干张，避免用户反复登录把表撑起来。"""

    limit = settings.TOKEN_MAX_PER_USER
    stale = list(
        AuthToken.objects.filter(user=user, revoked_at__isnull=True)
        .exclude(pk=keep.pk)
        .order_by("-created_at")
        .values_list("pk", flat=True)[limit - 1 :]
    )
    if stale:
        AuthToken.objects.filter(pk__in=stale).update(revoked_at=timezone.now())

