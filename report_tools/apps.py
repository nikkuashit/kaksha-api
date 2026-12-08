from django.apps import AppConfig


class ReportToolsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "report_tools"
    verbose_name = "Report tools (absentee report, custom lists, report queue, banners)"
