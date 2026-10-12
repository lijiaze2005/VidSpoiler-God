from __future__ import annotations

from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .tokens import authenticate_token


class BearerTokenAuthentication(BaseAuthentication):
    """`Authorization: Bearer <token>`。凭证无效时返回 401，客户端据此弹登录框。"""

    keyword = "Bearer"

    def authenticate(self, request):  # type: ignore[no-untyped-def]
        header = request.headers.get("Authorization", "")
        if not header:
            return None
        parts = header.split()
        if len(parts) != 2 or parts[0].lower() != self.keyword.lower():
            raise AuthenticationFailed("凭证格式不正确，应为 Bearer <token>")
        token = authenticate_token(parts[1])
        if token is None:
            raise AuthenticationFailed("登录已过期或被停用，请重新登录")
        return (token.user, token)

    def authenticate_header(self, request):  # type: ignore[no-untyped-def]
        return self.keyword

