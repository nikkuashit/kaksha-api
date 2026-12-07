"""Helpers for turning exceptions into client-safe messages."""
import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError

GENERIC_ERROR = "Something went wrong. Please try again."


def client_message(exc, logger=None, generic=GENERIC_ERROR):
    """Message safe to show an API client for `exc`.

    ValidationError text comes from our own code and is deliberately
    user-facing, so it is passed through. Anything else is logged with its
    traceback and replaced by `generic` (no internals leak).
    """
    if isinstance(exc, DjangoValidationError):
        return "; ".join(str(m) for m in exc.messages)
    if isinstance(exc, DRFValidationError):
        detail = exc.detail
        if isinstance(detail, (list, tuple)):
            return "; ".join(str(d) for d in detail)
        return str(detail)
    (logger or logging.getLogger("kaksha")).error(
        "Unexpected %s while handling request", type(exc).__name__,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return generic
