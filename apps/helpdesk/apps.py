from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class HelpdeskConfig(AppConfig):
    name = "apps.helpdesk"
    verbose_name = _("Help desk tools")
    default_auto_field = "django.db.models.BigAutoField"
