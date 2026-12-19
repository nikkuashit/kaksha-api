"""Console home numbers and search: role-shaped, business facts only."""
from datetime import timedelta

import pytest
from django.utils import timezone

from notifications.models_hub import record_usage
from tenants.models import Organization, Subscription, SubscriptionPlan
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
OV, SEARCH = '/platform/overview/', '/platform/search/'


def school(name, slug, status=None, trial_in=None, city='Korba'):
    org = Organization.objects.create(name=name, slug=slug, email=f'{slug}@k.test', city=city)
    if status:
        plan = SubscriptionPlan.objects.first() or SubscriptionPlan.objects.create(name='Std', slug='std', price=0)
        today = timezone.localdate()
        Subscription.objects.create(organization=org, plan=plan, status=status, start_date=today,
                                    end_date=today + timedelta(days=365),
                                    trial_end_date=today + timedelta(days=trial_in) if trial_in is not None else None)
    return org


def test_every_role_gets_only_the_blocks_it_may_see(owner):
    school('Sunrise', 'sunrise', 'active')
    owner_body = bearer(owner).get(OV).json()
    assert set(owner_body) == {'schools', 'usage', 'tickets'}
    shape = {role: set(bearer(make_member(role, f'{role}-ov')).get(OV).json()) for role in ROLES}
    assert shape['accounts'] == {'schools', 'usage'} and shape['analyst'] == {'schools', 'usage'}
    assert shape['sales'] == {'schools'} and shape['support'] == {'schools', 'tickets'}


def test_school_numbers_count_states_new_schools_and_ending_trials(owner):
    base = Organization.objects.count()                # the database already holds a built-in default organization
    school('A', 'a', 'active')
    school('B', 'b', 'trial', trial_in=3)
    school('C', 'c', 'trial', trial_in=30)
    school('D', 'd')                                   # no subscription at all
    body = bearer(owner).get(OV).json()['schools']
    assert body['total'] == base + 4 and body['by_state']['active'] == 1 and body['by_state']['trial'] == 2
    assert body['by_state']['none'] == base + 1 and body['new_last_30_days'] >= 4
    assert [t['slug'] for t in body['trials_ending_soon']] == ['b']
    assert body['students'] == 0


def test_student_numbers_are_a_count_and_nothing_personal_is_in_the_answer(owner, org_a, make_client):
    from tests.bugfix.money_helpers import make_fee
    make_fee(org_a)                                    # creates a student in the school
    body = bearer(owner).get(OV).json()
    assert body['schools']['students'] >= 1
    text = str(body)
    assert isinstance(body['schools']['students'], int)
    assert 'Zainab' not in text and 'Qureshi' not in text


def test_usage_adds_up_messages_and_cost_by_channel(owner, org_a, org_b):
    record_usage(org_a, 'whatsapp', 'fee_due_soon', cost='0.35', count=2)
    record_usage(org_b, 'whatsapp', 'bus_arriving', cost='0.35', count=1)
    record_usage(org_a, 'sms', 'fee_due_soon', cost='0.20', count=1)
    usage = bearer(owner).get(OV).json()['usage']
    assert usage['by_channel']['whatsapp']['messages'] == 3 and usage['total_cost'] == '0.90'   # cost is per call
    assert usage['by_channel']['sms']['cost'] == '0.20'


def test_school_users_and_strangers_are_refused(org_a, make_client, anon_client):
    c = make_client(org_a, 'school_admin')
    assert c.get(OV).status_code == 403 and c.get(SEARCH + '?q=sun').status_code == 403
    assert anon_client.get(OV).status_code in (401, 403)


def test_search_finds_schools_by_name_slug_email_and_city_with_a_link(owner):
    a = school('Sunrise Public School', 'sunrise', city='Raipur')
    school('Moonlight Academy', 'moon', city='Korba')
    c = bearer(owner)
    for q in ('sunrise', 'SUNR', 'Raipur', 'sunrise@k'):
        r = c.get(SEARCH + f'?q={q}').json()['results']
        assert [x['title'] for x in r] == ['Sunrise Public School'], q
    hit = c.get(SEARCH + '?q=sun').json()['results'][0]
    assert hit['href'] == f'/platform/schools/{a.id}' and hit['type'] == 'school' and 'Raipur' in hit['subtitle']


def test_search_needs_two_letters_limits_results_and_survives_odd_input(owner):
    for i in range(12):
        school(f'School {i}', f's{i}')
    c = bearer(owner)
    assert c.get(SEARCH + '?q=s').json()['results'] == [] and c.get(SEARCH).json()['results'] == []
    assert len(c.get(SEARCH + '?q=School').json()['results']) == 8
    for odd in ("'; DROP TABLE x;--", '%', '_', '<script>'):
        assert c.get(SEARCH, {'q': odd}).status_code == 200


def test_every_platform_role_can_search_schools(owner):
    school('Sunrise', 'sunrise')
    for role in ROLES:
        assert len(bearer(make_member(role, f'{role}-se')).get(SEARCH + '?q=sunrise').json()['results']) == 1
