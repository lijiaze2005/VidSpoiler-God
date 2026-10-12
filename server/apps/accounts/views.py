from __future__ import annotations

from typing import ClassVar

from django.contrib.auth import authenticate
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import User
from .serializers import (
    LoginSerializer,
    PasswordChangeSerializer,
    RegisterSerializer,
    session_payload,
)
from .tokens import issue_token, revoke_others, revoke_token


class HealthView(APIView):
    """存活检查：本机软件用它判断服务器是否可达。"""

    permission_classes: ClassVar[list[type]] = [AllowAny]
    authentication_classes: ClassVar[list[type]] = []

    def get(self, request: Request) -> Response:
        return Response({"status": "ok", "service": "vtw-server", "version": "0.1.0"})


class RegisterView(APIView):
    permission_classes: ClassVar[list[type]] = [AllowAny]
    authentication_classes: ClassVar[list[type]] = []

    def post(self, request: Request) -> Response:
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        raw, token = issue_token(user, device_label=_device_label(request))
        return Response(
            session_payload(user, raw, token.expires_at),
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    permission_classes: ClassVar[list[type]] = [AllowAny]
    authentication_classes: ClassVar[list[type]] = []

    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        phone = serializer.validated_data["phone"]
        password = serializer.validated_data["password"]

        # 先分清「账号被停用」和「密码不对」：前者要告诉用户去找管理员，后者不能泄露账号是否存在
        candidate = User.objects.filter(phone=phone).first()
        if candidate is not None and not candidate.is_active:
            return Response(
                {"detail": "账号已被停用，请联系管理员"},
                status=status.HTTP_403_FORBIDDEN,
            )
        user = authenticate(request, username=phone, password=password)
        if user is None:
            return Response(
                {"detail": "手机号或密码不正确"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        raw, token = issue_token(user, device_label=_device_label(request))
        return Response(session_payload(user, raw, token.expires_at))


class LogoutView(APIView):
    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        token = getattr(request, "auth", None)
        if token is not None:
            revoke_token(token)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        token = getattr(request, "auth", None)
        return Response(
            {
                "user": {"phone": user.phone, "nickname": user.nickname},
                "expires_at": token.expires_at if token is not None else None,
            }
        )


class PasswordChangeView(APIView):
    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        user: User = request.user  # type: ignore[assignment]
        serializer = PasswordChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if not user.check_password(serializer.validated_data["old_password"]):
            return Response(
                {"detail": "原密码不正确"}, status=status.HTTP_400_BAD_REQUEST
            )
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])
        # 改完密码把别的设备踢下线，只保留当前这一张
        revoke_others(user, keep=getattr(request, "auth", None))
        return Response({"detail": "密码已更新，其它设备需要重新登录"})


def _device_label(request: Request) -> str:
    return request.headers.get("User-Agent", "")[:80]

