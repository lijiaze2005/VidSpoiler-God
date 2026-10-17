from django.apps import AppConfig


class CloudConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.cloud"
    verbose_name = "Supabase 云端数据"
