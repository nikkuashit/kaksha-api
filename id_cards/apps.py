from django.apps import AppConfig


class IdCardsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "id_cards"
    verbose_name = "ID Cards"

    def ready(self):
        from . import signals  # noqa: F401
