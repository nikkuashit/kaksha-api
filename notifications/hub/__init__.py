"""Notification Hub. Features call ``publish()``; ``process_notifications`` (cron) does the sending."""


def publish(*args, **kwargs):
    from .catalog import publish as _publish
    return _publish(*args, **kwargs)


def hub_enabled(organization):
    from .engine import hub_enabled as _enabled
    return _enabled(organization)


def publish_many(*args, **kwargs):
    from .bulk import publish_many as _publish_many
    return _publish_many(*args, **kwargs)
