from __future__ import annotations

from django.urls import path

from .views import SyncDetailView, SyncListView, SyncPushView

urlpatterns = [
    path("documents", SyncPushView.as_view(), name="sync-push"),
    path("documents/list", SyncListView.as_view(), name="sync-list"),
    path("documents/<str:remote_key>", SyncDetailView.as_view(), name="sync-detail"),
]

