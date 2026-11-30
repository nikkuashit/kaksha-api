"""Authentication helpers for the School API.

DRF uses plain SimpleJWT `JWTAuthentication` (see settings.REST_FRAMEWORK), so
an invalid or EXPIRED token yields 401 and clients can refresh. Middleware
that needs the user before DRF runs uses `get_jwt_user`, which authenticates
at most once per request.
"""
from rest_framework_simplejwt.authentication import JWTAuthentication

_UNSET = object()


def get_jwt_user(request):
    """The user behind the request's valid JWT, or None.

    Never raises: a missing, malformed, expired or revoked token yields None
    (DRF's own authentication later turns that into a 401 where needed).
    The result is cached on the request so middleware does not repeat the work.
    """
    cached = getattr(request, '_jwt_user', _UNSET)
    if cached is not _UNSET:
        return cached
    user = None
    try:
        result = JWTAuthentication().authenticate(request)
        if result is not None:
            user = result[0]
    except Exception:
        user = None
    request._jwt_user = user
    return user
