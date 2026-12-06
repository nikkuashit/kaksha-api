"""
Push pipeline: send_push(users, title, body, data) and notify_and_push(...).

* Credentials come from FIREBASE_CREDENTIALS_FILE or FIREBASE_CREDENTIALS_JSON.
  Not configured -> logged once, every call is a no-op.
* Only active DeviceTokens of the given users are used; when `organization` is
  given, users whose profile is in another school are dropped (never cross
  schools).
* Tokens FCM reports as unregistered / invalid are deactivated.
* Nothing here raises: callers must never fail because push failed.
"""
import json
import logging

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

APP_NAME = 'kaksha-push'
_INVALID_TOKEN_ERRORS = {'UnregisteredError', 'SenderIdMismatchError', 'InvalidArgumentError'}
_CHUNK = 500
_warned = False

try:  # pragma: no cover - import guard
    from firebase_admin import messaging
except Exception:  # pragma: no cover
    messaging = None


def _get_app():
    """Return the initialised firebase app, or None when push is not configured."""
    global _warned
    if messaging is None:
        return None
    import firebase_admin
    from firebase_admin import credentials
    try:
        return firebase_admin.get_app(APP_NAME)
    except ValueError:
        pass
    path = getattr(settings, 'FIREBASE_CREDENTIALS_FILE', '') or ''
    raw = getattr(settings, 'FIREBASE_CREDENTIALS_JSON', '') or ''
    if not path and not raw:
        if not _warned:
            logger.info('Push disabled: FIREBASE_CREDENTIALS_FILE/JSON not set')
            _warned = True
        return None
    try:
        cred = credentials.Certificate(path if path else json.loads(raw))
        return firebase_admin.initialize_app(cred, name=APP_NAME)
    except Exception as exc:
        logger.error('Push disabled: could not initialise Firebase (%s)', exc)
        return None


def _active_tokens(users, organization=None):
    from .models import DeviceToken
    user_ids = [getattr(u, 'pk', u) for u in users]
    if not user_ids:
        return []
    qs = DeviceToken.objects.filter(user_id__in=user_ids, is_active=True)
    if organization is not None:
        qs = qs.filter(user__profile__organization=organization)
    return list(qs.values_list('token', flat=True).distinct())


def send_push(users, title, body, data=None, organization=None):
    """Push to the active tokens of `users`. Returns the number delivered."""
    from tenants.demo import in_demo_context
    if in_demo_context(organization):   # the demo school never reaches the real provider
        return 0
    try:
        app = _get_app()
        if app is None:
            return 0
        tokens = _active_tokens(users, organization)
        if not tokens:
            return 0
        payload = {str(k): str(v) for k, v in (data or {}).items()}
        sent = 0
        for i in range(0, len(tokens), _CHUNK):
            chunk = tokens[i:i + _CHUNK]
            msg = messaging.MulticastMessage(
                tokens=chunk,
                notification=messaging.Notification(title=title, body=body),
                data=payload,
            )
            resp = messaging.send_each_for_multicast(msg, app=app)
            sent += resp.success_count
            _process_responses(chunk, resp.responses)
        return sent
    except Exception:
        logger.exception('send_push failed')
        return 0


def _process_responses(tokens, responses):
    from .models import DeviceToken
    now = timezone.now()
    ok, dead = [], []
    for token, r in zip(tokens, responses):
        if r.success:
            ok.append(token)
        elif type(r.exception).__name__ in _INVALID_TOKEN_ERRORS:
            dead.append((token, str(r.exception)))
    if ok:
        DeviceToken.objects.filter(token__in=ok).update(last_used_at=now, failure_count=0)
    for token, err in dead:
        DeviceToken.objects.filter(token=token).update(is_active=False, last_error=err[:500])


def notify_and_push(user_ids, organization, title, body, event_type='',
                    related_model='', related_object_id=None, data=None):
    """Create the in-app Notification for each user, then push. Never raises."""
    try:
        from django.contrib.auth.models import User
        from .models import Notification
        ids = list(dict.fromkeys(user_ids))
        if organization is not None:
            ids = list(User.objects.filter(
                pk__in=ids, profile__organization=organization
            ).values_list('pk', flat=True))
        if not ids:
            return 0
        Notification.objects.bulk_create([
            Notification(
                user_id=uid, title=title[:200], body=body, channel='in_app',
                event_type=event_type, related_model=related_model,
                related_object_id=related_object_id, status='sent', sent_at=timezone.now(),
            ) for uid in ids
        ])
        payload = {'event_type': event_type, 'related_model': related_model,
                   'related_object_id': related_object_id or ''}
        payload.update(data or {})
        send_push(ids, title, body, payload, organization=organization)
        return len(ids)
    except Exception:
        logger.exception('notify_and_push failed')
        return 0
