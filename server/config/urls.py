from __future__ import annotations

from django.contrib import admin
from django.urls import include, path

from apps.accounts.views import HealthView

admin.site.site_header = "VidSpoiler · 管理后台"
admin.site.site_title = "VidSpoiler"
admin.site.index_title = "用户与数据管理"
# 顶部「查看站点」指向软件界面：后台与本机应用在同一个地址下，点一下就回去
admin.site.site_url = "/"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/health", HealthView.as_view(), name="health"),
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/sync/", include("apps.sync.urls")),
    path("", include("apps.accounts.web_urls")),
]

