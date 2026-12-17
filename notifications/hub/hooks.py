"""Signal hooks that publish hub events from other apps (connected in notifications.apps.ready)."""
from django.db.models.signals import post_save


def _on_fee_payment(sender, instance, created, **kwargs):
    if created:
        from .publishers import publish_fee_receipt
        publish_fee_receipt(instance)      # gated by HubSettings.enabled, never raises


def connect():
    post_save.connect(_on_fee_payment, sender='fees.FeePayment', dispatch_uid='hub_fee_receipt')
