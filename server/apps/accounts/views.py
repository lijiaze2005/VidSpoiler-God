from __future__ import annotations

from typing import ClassVar

from django.contrib.auth import authenticate
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import DEFAULT_RESET_PASSWORD, ResetState, User
from .serializers import (
    LoginSerializer,
    PasswordChangeSerializer,
    PasswordResetRequestSerializer,
    QuotaCheckSerializer,
    QuotaSpendSerializer,
    RegisterSerializer,
    SelfServicePasswordChangeSerializer,
    session_payload,
)
from .tokens import issue_token, revoke_all, revoke_others, revoke_token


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


class PasswordResetRequestView(APIView):
    """登录页「联系管理员重置密码」：提交申请，并把当前进度报给用户。

    一个接口管两件事，是因为用户在界面上只按一次「提交」：第一次进来是申请
    （none → requested），管理员重置过之后再进来就是看结果（done）。
    """

    permission_classes: ClassVar[list[type]] = [AllowAny]
    authentication_classes: ClassVar[list[type]] = []

    def post(self, request: Request) -> Response:
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(phone=serializer.validated_data["phone"]).first()
        if user is None:
            return Response(
                {
                    "state": "unknown",
                    "detail": "这个手机号还没有注册过，请检查号码，或先去注册一个账号",
                }
            )
        if user.reset_state == ResetState.DONE:
            return Response(
                {
                    "state": "done",
                    "detail": (
                        "已重置密码：管理员已把你的密码重置为初始密码 "
                        f"{DEFAULT_RESET_PASSWORD}，请用它登录后立即修改成你自己的新密码"
                    ),
                }
            )
        if user.reset_state != ResetState.REQUESTED:
            user.reset_state = ResetState.REQUESTED
            user.reset_requested_at = timezone.now()
            user.save(update_fields=["reset_state", "reset_requested_at"])
        return Response(
            {
                "state": "requested",
                "detail": (
                    "已提交重置申请，请等待管理员重置。重置后的初始密码是 "
                    f"{DEFAULT_RESET_PASSWORD}，登录后请立即修改成你自己的新密码"
                ),
            }
        )


class SelfServicePasswordChangeView(APIView):
    """登录页自助改密码：凭手机号 + 原密码，不需要登录态。"""

    permission_classes: ClassVar[list[type]] = [AllowAny]
    authentication_classes: ClassVar[list[type]] = []

    def post(self, request: Request) -> Response:
        serializer = SelfServicePasswordChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(phone=serializer.validated_data["phone"]).first()
        if user is not None and not user.is_active:
            return Response(
                {"detail": "账号已被停用，请联系管理员"},
                status=status.HTTP_403_FORBIDDEN,
            )
        # 不区分「号码没注册」和「原密码不对」：和登录接口一个口径，不给枚举账号留口子
        if user is None or not user.check_password(serializer.validated_data["old_password"]):
            return Response(
                {"detail": "手机号或原密码不正确"}, status=status.HTTP_400_BAD_REQUEST
            )
        user.set_password(serializer.validated_data["new_password"])
        # 改完密码，"等待重置 / 已重置"这件事就结束了
        user.reset_state = ResetState.NONE
        user.reset_requested_at = None
        user.save(update_fields=["password", "reset_state", "reset_requested_at"])
        # 这时候用户还没登录，本机也没有凭证可留，所以把该账号的凭证全部吊销
        revoke_all(user)
        return Response({"detail": "密码已更新，请用新密码登录"})


def _device_label(request: Request) -> str:
    return request.headers.get("User-Agent", "")[:80]


def _quota_payload(user: User) -> dict[str, object]:
    """额度状态：本机应用拿它显示，也拿它决定要不要拦在提交前。"""

    allowed, reason = user.can_transcribe(1)
    return {
        "mode": user.effective_mode,
        "allowed": allowed,
        "reason": reason,
        "remaining_minutes": user.remaining_minutes,
        "quota_minutes": user.quota_minutes,
        "used_minutes": round(user.used_minutes, 3),
    }


class QuotaView(APIView):
    """我的额度状态。"""

    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        return Response(_quota_payload(request.user))  # type: ignore[arg-type]


class QuotaCheckView(APIView):
    """转写前问一句能不能跑：按预计时长拦，跑完再按实际时长结算。"""

    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        serializer = QuotaCheckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user: User = request.user  # type: ignore[assignment]
        allowed, reason = user.can_transcribe(serializer.validated_data["estimated_seconds"])
        return Response({**_quota_payload(user), "allowed": allowed, "reason": reason})


class QuotaSpendView(APIView):
    """跑完结算实际用量；用超了也照实记，剩余额度由 remaining_minutes 兜底。"""

    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        serializer = QuotaSpendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user: User = request.user  # type: ignore[assignment]
        user.used_minutes = round(
            user.used_minutes + serializer.validated_data["seconds"] / 60, 3
        )
        user.save(update_fields=["used_minutes"])
        return Response(_quota_payload(user))

