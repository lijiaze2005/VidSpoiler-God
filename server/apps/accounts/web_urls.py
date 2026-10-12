from __future__ import annotations

from django.urls import path

from . import web_views

app_name = "accounts"

urlpatterns = [
    path("", web_views.home, name="home"),
    path("register/", web_views.register, name="register"),
    path("login/", web_views.login_view, name="login"),
    path("logout/", web_views.logout_view, name="logout"),
    path("account/", web_views.account, name="account"),
]
