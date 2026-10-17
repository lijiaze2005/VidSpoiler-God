from __future__ import annotations

from django.urls import path

from .views import (
    LoginView,
    LogoutView,
    MeView,
    PasswordChangeView,
    PasswordResetRequestView,
    QuotaCheckView,
    QuotaSpendView,
    QuotaView,
    RegisterView,
    SelfServicePasswordChangeView,
)

urlpatterns = [
    path("register", RegisterView.as_view(), name="register"),
    path("login", LoginView.as_view(), name="login"),
    path("logout", LogoutView.as_view(), name="logout"),
    path("me", MeView.as_view(), name="me"),
    path("password", PasswordChangeView.as_view(), name="password"),
    # 登录页上的两条路：忘记密码申请重置、凭原密码自助改密码（都不需要登录态）
    path(
        "password/reset-request",
        PasswordResetRequestView.as_view(),
        name="password-reset-request",
    ),
    path(
        "password/change",
        SelfServicePasswordChangeView.as_view(),
        name="password-change",
    ),
    # 付费门（先按额度模拟）：查状态、转写前检查、跑完结算
    path("quota", QuotaView.as_view(), name="quota"),
    path("quota/check", QuotaCheckView.as_view(), name="quota-check"),
    path("quota/spend", QuotaSpendView.as_view(), name="quota-spend"),
]

