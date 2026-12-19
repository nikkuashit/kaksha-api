"""School directory, school page and support actions in the company console."""
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import UserProfile
from tenants.models import AuditLog, Organization, Subscription, SubscriptionPlan
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
LIST = '/platform/schools/'
User = get_user_model()


def school(name='Sunrise', slug='sunrise', status='active', city='Korba'):
    org = Organization.objects.create(name=name, slug=slug, email=f'{slug}@k.test', city=city)
    if status:
        from tenants.features import FEATURE_KEYS
        plan = SubscriptionPlan.objects.first() or SubscriptionPlan.objects.create(
            name='Std', slug='std', price=0, features={k: True for k in FEATURE_KEYS})
        today = timezone.localdate()
        Subscription.objects.create(organization=org, plan=plan, status=status, start_date=today,
                                    end_date=today + timedelta(days=365))
    return org


def admin_of(org, username='principal', last_login=None):
    user = User.objects.create_user(username, f'{username}@k.test', 'Old@12345', first_name='Asha', last_name='Verma')
    if last_login:
        user.last_login = last_login
        user.save(update_fields=['last_login'])
    profile = UserProfile(user=user, role='school_admin', organization=org)
    profile._skip_student_signal = profile._skip_parent_signal = True
    profile.save()
    return user


def url(org, tail=''):
    return f'{LIST}{org.id}/{tail}'


# ------------------------------------------------------------------ directory and page


def test_every_platform_role_can_list_and_open_a_school_but_school_users_cannot(owner, org_a, make_client):
    org = school()
    for role in ROLES:
        c = bearer(make_member(role, f'{role}-sc'))
        assert c.get(LIST).status_code == 200 and c.get(url(org)).status_code == 200, role
    for role in ('school_admin', 'school_staff', 'parent'):
        assert make_client(org_a, role).get(LIST).status_code == 403
    assert APIClient().get(LIST).status_code in (401, 403)


def test_list_search_state_filter_and_paging(owner):
    school('Sunrise Public', 'sunrise', 'active', 'Raipur')
    school('Moonlight', 'moon', 'trial', 'Korba')
    school('Starlight', 'star', None, 'Korba')
    c = bearer(owner)
    names = lambda r: [x['name'] for x in r.json()['results'] if x['slug'] in ('sunrise', 'moon', 'star')]   # noqa: E731
    assert names(c.get(LIST + '?q=raipur')) == ['Sunrise Public']
    assert names(c.get(LIST + '?state=trial')) == ['Moonlight']
    assert names(c.get(LIST + '?state=none')) == ['Starlight']
    assert names(c.get(LIST + '?state=active')) == ['Sunrise Public']
    body = c.get(LIST + '?page_size=1').json()
    assert len(body['results']) == 1 and body['count'] >= 3 and body['next']


def test_list_rows_carry_business_facts_only(owner, org_a):
    from tests.bugfix.money_helpers import make_fee
    make_fee(org_a)                                           # gives the school a student
    admin_of(org_a, last_login=timezone.now())
    row = next(r for r in bearer(owner).get(LIST + f'?q={org_a.slug}').json()['results'] if r['slug'] == org_a.slug)
    assert row['students'] >= 1 and row['last_admin_login']
    assert set(row) == {'id', 'name', 'slug', 'city', 'state', 'email', 'is_active', 'created_at', 'subscription',
                        'students', 'last_admin_login'}


def test_the_school_page_shows_counts_admins_plan_and_never_student_names(owner, org_a):
    from tests.bugfix.money_helpers import make_fee
    fee = make_fee(org_a)
    admin_of(org_a, 'principal')
    body = bearer(owner).get(url(org_a)).json()
    assert body['counts']['students'] >= 1 and body['counts']['admins'] == 1
    assert body['admins'][0]['username'] == 'principal' and body['admins'][0]['last_login'] is None
    assert fee.student.last_name not in str(body) or not fee.student.last_name
    assert fee.student.admission_number not in str(body)
    assert bearer(owner).get(LIST + '00000000-0000-0000-0000-000000000000/').status_code == 404


def test_health_and_switches_are_for_support_and_the_owner_only(owner):
    org = school()
    admin_of(org)
    has = {role: ('health' in bearer(make_member(role, f'{role}-h')).get(url(org)).json()) for role in ROLES}
    assert has == {'sales': False, 'accounts': False, 'support': True, 'analyst': False}
    body = bearer(owner).get(url(org)).json()
    assert body['health']['admins_never_signed_in'] == 1 and body['health']['hub_enabled'] is False
    assert body['features']['transport'] is True and body['feature_overrides'] == {}


# ------------------------------------------------------------------ feature switches


def test_support_switches_a_feature_off_and_back_and_the_school_log_shows_it(owner):
    org = school()
    support = bearer(make_member('support', 'sue'))
    r = support.patch(url(org, 'features/'), {'features': {'transport': False}}, format='json')
    assert r.status_code == 200 and r.json()['features']['transport'] is False and r.json()['feature_overrides'] == {'transport': False}
    row = AuditLog.objects.filter(organization=org, action='update').latest('created_at')
    assert row.changes['extra']['platform_user'] == 'sue' and row.changes['extra']['changed_features'] == ['transport']
    back = support.patch(url(org, 'features/'), {'features': {'transport': None}}, format='json')
    assert back.json()['features']['transport'] is True and back.json()['feature_overrides'] == {}


def test_bad_switch_requests_are_refused_and_other_roles_cannot_use_it(owner):
    org = school()
    c = bearer(owner)
    assert c.patch(url(org, 'features/'), {'features': {'nope': True}}, format='json').status_code == 400
    assert c.patch(url(org, 'features/'), {'features': {'hr': 'yes'}}, format='json').status_code == 400
    assert c.patch(url(org, 'features/'), {}, format='json').status_code == 400
    assert c.patch(url(school('X', 'x', None), 'features/'), {'features': {'hr': False}}, format='json').status_code == 400
    for role in ('sales', 'accounts', 'analyst'):
        assert bearer(make_member(role, f'{role}-f')).patch(url(org, 'features/'), {'features': {'hr': False}}, format='json').status_code == 403


# ------------------------------------------------------------------ helping a school admin back in


def test_support_resets_a_school_admins_password_once_and_it_must_be_changed(owner):
    org = school()
    admin = admin_of(org, 'principal')
    support = bearer(make_member('support', 'sue'))
    r = support.post(url(org, 'reset-admin-password/'), {'user_id': admin.pk}, format='json')
    assert r.status_code == 200
    pw = r.json()['temporary_password']
    assert len(pw) == 16 and r.json()['username'] == 'principal'
    assert APIClient().post('/auth/login/', {'username': 'principal', 'password': 'Old@12345'}, format='json').status_code == 400
    login = APIClient().post('/auth/login/', {'username': 'principal', 'password': pw}, format='json')
    assert login.status_code == 200 and login.json()['user']['must_change_password'] is True
    log = AuditLog.objects.filter(organization=org, action='update').latest('created_at')
    assert log.changes['extra']['admin_reset_for'] == 'principal' and pw not in str(log.changes)
    assert log.changes['extra']['platform_user'] == 'sue'


def test_only_a_school_admin_of_that_school_can_be_reset_and_only_by_the_right_roles(owner, org_a, make_client):
    org = school()
    other_admin = admin_of(school('Other', 'other'), 'otheradmin')
    staff = make_client(org_a, 'school_staff').user
    support = bearer(make_member('support', 'sue'))
    for target in (other_admin.pk, staff.pk, 99999, 'x', None):
        assert support.post(url(org, 'reset-admin-password/'), {'user_id': target}, format='json').status_code == 404
    for role in ('sales', 'accounts', 'analyst'):
        assert bearer(make_member(role, f'{role}-r')).post(url(org, 'reset-admin-password/'), {'user_id': 1}, format='json').status_code == 403


def test_an_inactive_school_admin_is_switched_back_on_by_the_reset(owner):
    org = school()
    admin = admin_of(org, 'locked')
    admin.is_active = False
    admin.save(update_fields=['is_active'])
    bearer(owner).post(url(org, 'reset-admin-password/'), {'user_id': admin.pk}, format='json')
    admin.refresh_from_db()
    assert admin.is_active is True


def test_platform_staff_still_cannot_open_school_data(owner, org_a):
    c = bearer(make_member('support', 'sue'), org_a)
    assert c.get('/academics/students/').status_code == 403
