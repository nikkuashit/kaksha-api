"""Notification Hub. Features call ``publish()``; ``process_notifications`` (cron) does the sending."""


def publish(*args, **kwargs):
    from .catalog import publish as _publish
    return _publish(*args, **kwargs)


def hub_enabled(organization):
    from .engine import hub_enabled as _enabled
    return _enabled(organization)
