"""Look-in access: a company team member views ONE school, read-only, for a short time, for a stated reason.

How it works (all server side):
* ``start`` records the reason and a 30 minute window, and writes an audit row INTO THE SCHOOL'S OWN LOG.
* ``TenantMiddleware`` sees a request from that person naming that school while the window is open and serves it as
  a read-only viewer: writes and the medical and counselling apps are refused (the same rule as school-chain viewers).
* ``KakshaJWTAuthentication`` gives the person's user object an in-memory, unsaveable school-admin profile so existing
  permission checks work. Nothing about the person's account changes in the database.
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from accounts.models import UserProfile

from .models import LookInSession

MIN_REASON = 10
MAX_REASON = 500


def _refuse(*args, **kwargs):
    raise PermissionError('A look-in profile is read-only: it cannot be saved or deleted.')


def attach_viewer_profile(user, organization):
    """Put an in-memory school-admin profile on ``user`` for this request. Its save and delete are replaced by
    refusals on THIS INSTANCE, so nothing can store it even by accident."""
    profile = UserProfile(user=user, role='school_admin', organization=organization, must_change_password=False)
    profile.save, profile.delete = _refuse, _refuse
    user._state.fields_cache['profile'] = profile
    return profile


def minutes():
    return int(getattr(settings, 'PLATFORM_LOOKIN_MINUTES', 30))


def active_session(user, organization, now=None):
    """The open look-in of this person in this school, or None."""
    if user is None or organization is None:
        return None
    now = now or timezone.now()
    return (LookInSession.objects.select_related('organization')
            .filter(member=user, organization=organization, ended_at__isnull=True, expires_at__gt=now).first())


def start(user, organization, reason, now=None):
    """Open a session (ending any other the person has open). Returns (session, None) or (None, error message)."""
    reason = ' '.join(str(reason or '').split())
    if len(reason) < MIN_REASON:
        return None, f'Please say why you need to look (at least {MIN_REASON} characters).'
    if len(reason) > MAX_REASON:
        return None, f'Please keep the reason under {MAX_REASON} characters.'
    if not organization.is_active:
        return None, 'This school is switched off.'
    now = now or timezone.now()
    LookInSession.objects.filter(member=user, ended_at__isnull=True).update(ended_at=now)
    return LookInSession.objects.create(member=user, organization=organization, reason=reason,
                                        expires_at=now + timedelta(minutes=minutes())), None


def end(user, now=None):
    """End the person's open sessions. Returns the sessions that were open."""
    now = now or timezone.now()
    open_ones = list(LookInSession.objects.select_related('organization').filter(member=user, ended_at__isnull=True,
                                                                                  expires_at__gt=now))
    LookInSession.objects.filter(member=user, ended_at__isnull=True).update(ended_at=now)
    return open_ones
