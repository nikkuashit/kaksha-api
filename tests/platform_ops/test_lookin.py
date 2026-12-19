"""Look-in access: read-only, one school, short, with a reason, visible to the school."""
from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import UserProfile
from platform_ops import lookin
from platform_ops.models import LookInSession
from tenants.models import AuditLog, Organization
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
REASON = 'The principal reports the fee report is blank'


def start(client, org, reason=REASON):
    return client.post(f'/platform/schools/{org.id}/look-in/', {'reason': reason}, format='json')


@pytest.fixture
def support():
    return make_member('support', 'sue')


# ------------------------------------------------------------------ starting and ending


def test_support_and_the_owner_may_start_one_but_sales_accounts_and_analyst_may_not(owner, org_a):
    for role in ('sales', 'accounts', 'analyst'):
        assert start(bearer(make_member(role, f'{role}-l')), org_a).status_code == 403
    assert start(bearer(make_member('support', 'sue')), org_a).status_code == 201
    assert start(bearer(owner), org_a).status_code == 201


def test_a_reason_is_required_and_the_school_must_exist_and_be_on(support, org_a):
    c = bearer(support)
    for bad in ('', 'short', 'x' * 501, None):
        r = start(c, org_a, bad)
        assert r.status_code == 400 and 'reason' in r.json(), bad
    assert c.post('/platform/schools/00000000-0000-0000-0000-000000000000/look-in/', {'reason': REASON}, format='json').status_code == 404
    Organization.objects.filter(pk=org_a.pk).update(is_active=False)
    assert start(c, org_a).status_code == 400
    assert LookInSession.objects.count() == 0


def test_starting_gives_thirty_minutes_and_ends_any_earlier_session_and_writes_the_schools_log(support, org_a, org_b):
    c = bearer(support)
    first = start(c, org_a).json()
    assert abs(timezone.datetime.fromisoformat(first['expires_at'].replace('Z', '+00:00')) - timezone.now() - timedelta(minutes=30)) < timedelta(seconds=10)
    start(c, org_b)
    assert LookInSession.objects.filter(ended_at__isnull=True).count() == 1                 # only one at a time
    row = AuditLog.objects.filter(organization=org_a, action='lookin_start').get()
    assert row.changes['extra']['reason'] == REASON and row.changes['extra']['platform_user'] == 'sue'


def test_ending_closes_it_and_is_logged(support, org_a):
    c = bearer(support)
    start(c, org_a)
    assert c.get('/platform/look-in/').json()['session']['school']['slug'] == org_a.slug
    assert c.post('/platform/look-in/end/').json() == {'ended': 1}
    assert c.get('/platform/look-in/').json()['session'] is None
    assert AuditLog.objects.filter(organization=org_a, action='lookin_end').exists()
    assert c.post('/platform/look-in/end/').json() == {'ended': 0}


# ------------------------------------------------------------------ what a look-in can and cannot do


def test_without_a_session_the_school_stays_closed_and_with_one_it_can_be_read(support, org_a):
    c = bearer(support, org_a)
    r = c.get('/academics/students/')
    assert r.status_code == 403 and r.json()['code'] == 'platform_staff_only'
    start(bearer(support), org_a)
    assert c.get('/academics/students/').status_code == 200


def test_a_look_in_is_read_only(support, org_a):
    start(bearer(support), org_a)
    c = bearer(support, org_a)
    for method, path in (('post', '/academics/students/'), ('patch', '/academics/sections/x/'), ('delete', '/academics/students/x/'),
                        ('put', '/tenants/identity/')):
        r = getattr(c, method)(path, {}, format='json')
        assert r.status_code == 403 and r.json().get('code') == 'group_viewer_read_only', (method, path, r.status_code)


def test_medical_and_counselling_records_stay_closed(support, org_a):
    start(bearer(support), org_a)
    c = bearer(support, org_a)
    for path in ('/health/students/x/', '/conduct/records/'):
        assert c.get(path).json().get('code') == 'group_viewer_restricted', path


def test_a_look_in_sees_only_the_school_it_was_opened_for(support, org_a, org_b):
    from tests.bugfix.money_helpers import make_fee
    fa, fb = make_fee(org_a), make_fee(org_b)
    start(bearer(support), org_a)
    r = bearer(support, org_a).get('/academics/students/')
    ids = [row['id'] for row in (r.json().get('results') if isinstance(r.json(), dict) else r.json())]
    assert str(fa.student.pk) in ids and str(fb.student.pk) not in ids
    other = bearer(support, org_b).get('/academics/students/')           # a different school: no session there
    assert other.status_code == 403 and other.json()['code'] == 'platform_staff_only'


def test_it_stops_at_expiry_and_when_ended(support, org_a):
    start(bearer(support), org_a)
    c = bearer(support, org_a)
    assert c.get('/academics/students/').status_code == 200
    LookInSession.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert c.get('/academics/students/').status_code == 403
    LookInSession.objects.update(expires_at=timezone.now() + timedelta(minutes=5))
    assert c.get('/academics/students/').status_code == 200
    bearer(support).post('/platform/look-in/end/')
    assert c.get('/academics/students/').status_code == 403


def test_one_persons_look_in_does_not_open_the_door_for_anyone_else(support, org_a):
    start(bearer(support), org_a)
    other = make_member('support', 'sam')
    assert bearer(other, org_a).get('/academics/students/').status_code == 403


def test_a_member_who_has_not_changed_the_first_password_cannot_look_in(org_a):
    new = make_member('support', 'fresh', must_change=True)
    lookin.start(new, org_a, REASON)
    assert bearer(new, org_a).get('/academics/students/').status_code == 403


def test_two_factor_is_required_for_a_look_in_when_it_is_switched_on(support, org_a, settings):
    start(bearer(support), org_a)
    settings.PLATFORM_REQUIRE_2FA = True
    assert bearer(support, org_a).get('/academics/students/').status_code == 403


def test_the_console_itself_keeps_working_during_a_look_in(support, org_a):
    start(bearer(support), org_a)
    assert bearer(support, org_a).get('/platform/me/').status_code == 200


# ------------------------------------------------------------------ nothing is stored


def test_the_borrowed_profile_is_never_saved(support, org_a):
    start(bearer(support), org_a)
    for _ in range(3):
        bearer(support, org_a).get('/academics/students/')
        bearer(support, org_a).get('/accounts/users/me/')
    assert not UserProfile.objects.filter(user=support).exists()
    assert not hasattr(type(support).objects.get(pk=support.pk), 'profile') or \
        not UserProfile.objects.filter(user_id=support.pk).exists()


def test_the_borrowed_profile_refuses_to_be_saved_or_deleted(support, org_a):
    profile = lookin.attach_viewer_profile(support, org_a)
    assert support.profile is profile and profile.role == 'school_admin'
    with pytest.raises(PermissionError):
        profile.save()
    with pytest.raises(PermissionError):
        profile.delete()
    assert not UserProfile.objects.filter(user_id=support.pk).exists()


def test_the_staff_members_own_role_in_the_console_does_not_change(support, org_a):
    start(bearer(support), org_a)
    me = bearer(support, org_a).get('/platform/me/').json()
    assert me['role'] == 'support' and me['everything'] is False


# ------------------------------------------------------------------ the school can see it


def test_the_school_sees_that_kaksha_support_is_looking_and_why(support, org_a, org_b, make_client):
    admin, other = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    assert admin.get('/support/look-in/').json()['results'] == []
    start(bearer(support), org_a)
    rows = admin.get('/support/look-in/').json()['results']
    assert len(rows) == 1 and rows[0]['by'] == 'Kaksha support' and rows[0]['reason'] == REASON
    assert 'sue' not in str(rows)                                       # the person's name is not given
    assert other.get('/support/look-in/').json()['results'] == []
    bearer(support).post('/platform/look-in/end/')
    assert admin.get('/support/look-in/').json()['results'] == []
    assert make_client(org_a, 'school_staff').get('/support/look-in/').status_code == 403


def test_a_broad_read_sweep_during_a_look_in_has_no_server_errors(support, org_a):
    from tests.bugfix.money_helpers import make_fee
    make_fee(org_a)
    start(bearer(support), org_a)
    c = bearer(support, org_a)
    for path in ('/academics/students/', '/academics/sections/', '/academics/grades/', '/academics/academic-years/',
                 '/fees/payments/', '/fees/student-fees/', '/hr/employees/', '/transport/routes/', '/accounts/users/',
                 '/tenants/branding/', '/tenants/identity/', '/notifications/hub/settings/', '/reports/dashboard/',
                 '/library/books/', '/inventory/items/', '/communications/announcements/'):
        assert c.get(path).status_code < 500, path
