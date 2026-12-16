"""Injectable clock: tests call ``set_now(dt)`` / ``advance(seconds)`` instead of freezegun."""
from datetime import timedelta

from django.utils import timezone

_override = None


def now():
    return _override or timezone.now()


def set_now(value):
    global _override
    _override = value


def advance(seconds=0, **kw):
    global _override
    _override = (_override or timezone.now()) + timedelta(seconds=seconds, **kw)
    return _override


def reset():
    global _override
    _override = None
