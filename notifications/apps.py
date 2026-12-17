from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "notifications"

    def ready(self):
        """Import signals when Django starts"""
        import notifications.signals  # noqa: F401
        from notifications.hub import hooks
        hooks.connect()
