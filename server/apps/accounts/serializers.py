from __future__ import annotations

import re

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import PHONE_PATTERN, User, normalize_phone


def _clean_phone(raw: str) -> str:
    phone = normalize_phone(raw)
    if not re.match(PHONE_PATTERN, phone):
        raise serializers.ValidationError("请输入 11 位大陆手机号")
    return phone


class RegisterSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    password = serializers.CharField(min_length=8, max_length=128, write_only=True)
    password_confirm = serializers.CharField(write_only=True)
    nickname = serializers.CharField(max_length=40, required=False, allow_blank=True)

    def validate_phone(self, value: str) -> str:
        phone = _clean_phone(value)
        if User.objects.filter(phone=phone).exists():
            raise serializers.ValidationError("该手机号已注册，请直接登录")
        return phone

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError({"password_confirm": "两次输入的密码不一致"})
        try:
            validate_password(attrs["password"])
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)}) from exc
        return attrs

    def create(self, validated_data: dict[str, object]) -> User:
        return User.objects.create_user(
            phone=validated_data["phone"],  # type: ignore[arg-type]
            password=validated_data["password"],  # type: ignore[arg-type]
            nickname=validated_data.get("nickname", ""),  # type: ignore[arg-type]
        )


class LoginSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    password = serializers.CharField(max_length=128, write_only=True)

    def validate_phone(self, value: str) -> str:
        return _clean_phone(value)


class QuotaCheckSerializer(serializers.Serializer):
    """转写前的额度检查：带上这段视频的预计时长。"""

    estimated_seconds = serializers.FloatField(min_value=0, max_value=60 * 60 * 100)


class QuotaSpendSerializer(serializers.Serializer):
    """跑完结算：这次实际处理的时长。"""

    seconds = serializers.FloatField(min_value=0, max_value=60 * 60 * 100)


class PasswordChangeSerializer(serializers.Serializer):
    old_password = serializers.CharField(max_length=128, write_only=True)
    new_password = serializers.CharField(min_length=8, max_length=128, write_only=True)
    new_password_confirm = serializers.CharField(write_only=True)

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        if attrs["new_password"] != attrs["new_password_confirm"]:
            raise serializers.ValidationError(
                {"new_password_confirm": "两次输入的新密码不一致"}
            )
        try:
            validate_password(attrs["new_password"])
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)}) from exc
        return attrs


def session_payload(user: User, token: str, expires_at) -> dict[str, object]:  # type: ignore[no-untyped-def]
    return {
        "token": token,
        "expires_at": expires_at,
        "user": {"phone": user.phone, "nickname": user.nickname},
    }

