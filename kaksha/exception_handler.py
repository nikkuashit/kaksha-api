"""Central DRF exception handler.

Normal API errors (validation, auth, permission, 404, throttling ...) are
delegated to DRF's default handler unchanged. Anything else is an unhandled
server error: it is logged with a request id and the client gets a generic
message, never internals. With DEBUG on, the exception is re-raised so Django's
debug page (and tests with raise_request_exception) still show the traceback.
"""
import logging
import uuid

from django.conf import settings
from django.core.exceptions import RequestDataTooBig, TooManyFieldsSent
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger("kaksha.api")

GENERIC_MESSAGE = "Something went wrong. Please try again."


def api_exception_handler(exc, context):
    # Django's ValidationError (invalid UUID / date in a raw ORM filter, model.clean ...) is a
    # client error, not a server error.
    if isinstance(exc, DjangoValidationError):
        messages = exc.message_dict if hasattr(exc, "error_dict") else exc.messages
        return Response({"detail": messages}, status=status.HTTP_400_BAD_REQUEST)

    # A request body over DATA_UPLOAD_MAX_MEMORY_SIZE (or with too many fields) is the client's doing. Newer
    # DRF/Django versions let this escape unhandled, which used to surface as a 500.
    if isinstance(exc, (RequestDataTooBig, TooManyFieldsSent)):
        return Response(
            {"detail": "The request is too large. Send a smaller file or less data."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    response = drf_exception_handler(exc, context)
    if response is not None:
        return response

    request = context.get("request")
    request_id = getattr(request, "_request_id", None) or uuid.uuid4().hex[:12]
    logger.error(
        "Unhandled exception [request_id=%s] %s %s",
        request_id,
        getattr(request, "method", "?"),
        getattr(request, "path", "?"),
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    if settings.DEBUG:
        return None  # let Django show the debug traceback
    resp = Response({"detail": GENERIC_MESSAGE}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    resp["X-Request-ID"] = request_id
    return resp
