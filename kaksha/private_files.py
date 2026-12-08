"""Private uploaded files behind signed, short-lived, school-scoped URLs.

Model
-----
Everything in MEDIA_ROOT is private unless its storage path starts with one
of settings.PUBLIC_MEDIA_PATH_PREFIXES (school logo, banners, branding).

* API responses contain ``/files/<token>/<filename>`` instead of
  ``/media/...``. The token is ``django.core.signing.dumps`` of
  ``{"p": <storage path>, "o": <school id or None>}``.
* ``GET /files/<token>/<filename>`` (``serve_private_file``) checks the
  signature and age (PRIVATE_FILE_URL_TTL_SECONDS, default 1 hour).

SECURITY MODEL (read this): the token is a *bearer capability*. ``<img src>``
and PDF links cannot send an Authorization header, so possession of a valid,
unexpired token is enough to download that one file. It is short-lived, tied
to one file, and tied to one school. If the request does carry a Bearer JWT,
the user's school must match the token's school, otherwise 403 (a logged-in
user of school B presenting a school A link is refused). Tokens are only ever
minted while serving an authenticated API response, which is where school
membership and role checks happen.

Paths mostly do not contain the school, so the school id is embedded at
signing time (``request.organization`` set by TenantMiddleware, falling back
to the request-scoped context var).

Clients must treat file URLs as expiring: re-fetch the list/detail instead of
caching URLs for more than a few minutes.
"""
import mimetypes
import os
import posixpath
import uuid
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

SALT = 'kaksha.private-file.v1'
INLINE_TYPES = ('image/', 'application/pdf')
# Never render these inline from our origin, even though they are "images".
NEVER_INLINE = ('image/svg+xml',)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def private_upload_path(prefix):
    """upload_to callable factory: ``<prefix>/<yyyy>/<mm>/<uuid4><ext>``."""
    prefix = prefix.strip('/')

    def _upload_to(instance, filename):
        ext = os.path.splitext(filename or '')[1].lower()[:10]
        now = timezone.now()
        return f'{prefix}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}{ext}'

    return _upload_to


def public_prefixes():
    return tuple(getattr(settings, 'PUBLIC_MEDIA_PATH_PREFIXES', ()))


def is_public_path(name):
    name = (name or '').replace('\\', '/').lstrip('/')
    return any(name.startswith(p) for p in public_prefixes())


def ttl_seconds():
    return int(getattr(settings, 'PRIVATE_FILE_URL_TTL_SECONDS', 3600))


def _current_org_id(request):
    org = getattr(request, 'organization', None) if request is not None else None
    if org is not None:
        return str(org.id)
    from tenants.context import get_current_organization_id
    cur = get_current_organization_id()
    return str(cur) if cur is not None else None


def make_token(name, org_id):
    return signing.dumps({'p': name, 'o': str(org_id) if org_id is not None else None}, salt=SALT, compress=True)


def sign_file_url(request, field_file):
    """Absolute (when a request is given) URL for a FieldFile, or None.

    Public-prefix files get their plain ``/media/...`` URL.
    """
    if not field_file:
        return None
    name = getattr(field_file, 'name', None) or str(field_file)
    if is_public_path(name):
        url = f"{settings.MEDIA_URL.rstrip('/')}/{quote(name.lstrip('/'))}"
    else:
        token = make_token(name, _current_org_id(request))
        url = f'/files/{token}/{quote(posixpath.basename(name))}'
    return request.build_absolute_uri(url) if request is not None else url


def resolve_inside_media(name):
    """Absolute path of `name` inside MEDIA_ROOT, or None if it escapes/missing."""
    if not name or '\x00' in name:
        return None
    root = os.path.realpath(str(settings.MEDIA_ROOT))
    full = os.path.realpath(os.path.join(root, name.replace('\\', '/').lstrip('/')))
    if full != root and not full.startswith(root + os.sep):
        return None
    return full if os.path.isfile(full) else None


def _stream(path, *, public=False):
    ctype = mimetypes.guess_type(path)[0] or 'application/octet-stream'
    inline = ctype.startswith(INLINE_TYPES) and ctype not in NEVER_INLINE
    resp = FileResponse(open(path, 'rb'), content_type=ctype)
    filename = os.path.basename(path)
    resp['Content-Disposition'] = (
        f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(filename)}"
    )
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Cache-Control'] = 'public, max-age=3600' if public else 'private, max-age=300'
    return resp


def _deny(status, detail):
    resp = HttpResponse(detail, status=status, content_type='text/plain')
    resp['Cache-Control'] = 'no-store'
    return resp


# --------------------------------------------------------------------------
# views
# --------------------------------------------------------------------------
def _make_throttle():
    """Light per-IP limit (PRIVATE_FILE_RATE, default 300/min)."""
    from rest_framework.throttling import AnonRateThrottle

    class _Throttle(AnonRateThrottle):
        scope = 'private_files'

        def get_cache_key(self, request, view):
            # per IP, whether or not a Bearer is present
            return self.cache_format % {'scope': self.scope, 'ident': self.get_ident(request)}

        def get_rate(self):
            return getattr(settings, 'PRIVATE_FILE_RATE', '300/min')

    return _Throttle


class ServePrivateFile(APIView):
    """GET /files/<token>/<name>  - see module docstring for the security model."""
    permission_classes = [AllowAny]
    throttle_classes = []  # set below (needs DRF fully imported)
    http_method_names = ['get', 'head', 'options']

    def get(self, request, token, name=''):
        try:
            data = signing.loads(token, salt=SALT, max_age=ttl_seconds())
            rel, token_org = data['p'], data.get('o')
        except (signing.BadSignature, KeyError, TypeError, AttributeError):
            return _deny(403, 'Invalid or expired link')

        user = request.user
        if getattr(user, 'is_authenticated', False) and token_org is not None:
            profile = getattr(user, 'profile', None)
            user_org = getattr(profile, 'organization_id', None) if profile else None
            if user_org is not None and str(user_org) != str(token_org):
                return _deny(403, 'This file belongs to another school')

        path = resolve_inside_media(rel)
        if path is None:
            raise Http404('Not found')
        return _stream(path)


ServePrivateFile.throttle_classes = [_make_throttle()]
serve_private_file = ServePrivateFile.as_view()


def serve_public_media(request, path):
    """GET /media/<path>: ONLY files under PUBLIC_MEDIA_PATH_PREFIXES (logos, banners)."""
    if request.method not in ('GET', 'HEAD') or not is_public_path(path):
        raise Http404('Not found')
    full = resolve_inside_media(path)
    if full is None:
        raise Http404('Not found')
    return _stream(full, public=True)
