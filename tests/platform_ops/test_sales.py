"""Sales tools: the landing page form, the leads pipeline, the funnel and trials."""
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from platform_ops.models import Lead, LeadActivity
from tenants.models import AuditLog, Organization, Subscription, SubscriptionPlan
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
FORM, LEADS = '/platform/public/leads/', '/platform/leads/'


@pytest.fixture(autouse=True)
def email(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'


@pytest.fixture
def sales():
    return make_member('sales', 'sal')


def web_form(**kw):
    data = {'school_name': 'Sunrise Public School', 'contact_name': 'Asha Verma', 'phone': '98765 43210',
            'email': 'asha@sunrise.in', 'city': 'Raipur', 'students_estimate': 450, 'message': 'Please call after 4 pm.'}
    data.update(kw)
    return APIClient().post(FORM, data, format='json', REMOTE_ADDR='5.5.5.5')


# ------------------------------------------------------------------ the public form


def test_the_landing_page_form_saves_a_lead_and_tells_nobody_anything_private():
    r = web_form()
    assert r.status_code == 200 and r.json() == {'received': True}
    lead = Lead.objects.get()
    assert lead.school_name == 'Sunrise Public School' and lead.phone == '+919876543210' and lead.source == 'website'
    assert lead.status == 'new' and lead.students_estimate == 450
    web = lead.activities.get(kind='web')
    assert 'after 4 pm' in web.body
    assert lead.activities.filter(kind='email').count() == 1       # what happened to the team alert is recorded too


def test_the_form_needs_a_school_and_a_real_mobile_number():
    for bad in ({'school_name': ''}, {'phone': ''}, {'phone': '12345'}, {'phone': '+14155550100'}, {'email': 'nope'},
                {'students_estimate': 'many'}):
        r = web_form(**bad)
        assert r.status_code == 400, bad
    assert Lead.objects.count() == 0


def test_a_robot_that_fills_the_hidden_field_gets_a_thank_you_and_nothing_is_saved():
    assert web_form(website='http://spam.example').json() == {'received': True}
    assert Lead.objects.count() == 0


def test_the_same_number_twice_in_a_day_is_one_lead():
    web_form()
    assert web_form(school_name='Same Again').status_code == 200
    assert Lead.objects.count() == 1


def test_the_form_is_limited_per_caller(monkeypatch):
    from rest_framework.throttling import SimpleRateThrottle
    monkeypatch.setattr(SimpleRateThrottle, 'THROTTLE_RATES', {**SimpleRateThrottle.THROTTLE_RATES, 'lead_form': '8/hour'})
    codes = [APIClient().post(FORM, {'school_name': f'S{i}', 'phone': f'98765432{i:02d}'}, format='json', REMOTE_ADDR='6.6.6.6').status_code
             for i in range(10)]
    assert codes[:8] == [200] * 8 and 429 in codes[8:]


def test_a_new_lead_can_be_emailed_to_the_team(settings):
    settings.LEAD_NOTIFY_EMAIL = 'sales@kaksha.test'
    web_form()
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ['sales@kaksha.test'] and 'Sunrise' in mail.outbox[0].subject
    settings.LEAD_NOTIFY_EMAIL = ''
    web_form(phone='9123456780')
    assert len(mail.outbox) == 1


def test_a_plain_browser_form_post_is_answered_with_a_redirect_back_to_the_page(settings):
    settings.FRONTEND_URL = 'https://kaksha.test'
    post = lambda data: APIClient().post(FORM, data, REMOTE_ADDR='7.7.7.7')            # form-encoded, like a browser   # noqa: E731
    ok = post({'school_name': 'Plain School', 'phone': '9876500077', 'contact_name': 'Ravi', 'city': 'Korba', 'website': ''})
    assert ok.status_code == 303 and ok['Location'] == 'https://kaksha.test/#call-thanks'
    assert Lead.objects.get().school_name == 'Plain School' and Lead.objects.get().phone == '+919876500077'
    bad = post({'school_name': 'No Phone', 'phone': '12'})
    assert bad.status_code == 303 and bad['Location'] == 'https://kaksha.test/#call-error' and Lead.objects.count() == 1
    robot = post({'school_name': 'Robot', 'phone': '9876500078', 'website': 'http://spam'})
    assert robot.status_code == 303 and robot['Location'].endswith('#call-thanks') and Lead.objects.count() == 1


# ------------------------------------------------------------------ the team's pipeline


def test_only_sales_and_the_owner_work_leads(owner):
    web_form()
    for role in ('support', 'accounts', 'analyst'):
        c = bearer(make_member(role, f'{role}-ld'))
        assert c.get(LEADS).status_code == 403 and c.post(LEADS, {'school_name': 'x'}, format='json').status_code == 403
    for who in (owner, make_member('sales', 'sal')):
        assert bearer(who).get(LEADS).status_code == 200


def test_list_filters(owner, sales):
    c = bearer(sales)
    a = c.post(LEADS, {'school_name': 'Alpha School', 'phone': '9876500001', 'city': 'Korba'}, format='json').json()['id']
    b = c.post(LEADS, {'school_name': 'Beta School', 'phone': '9876500002', 'city': 'Raipur'}, format='json').json()['id']
    c.patch(f'{LEADS}{b}/', {'status': 'lost', 'lost_reason': 'Chose another product', 'owner': None, 'follow_up_on': '2020-01-01'}, format='json')
    ids = lambda qs: sorted(r['id'] for r in c.get(LEADS + qs).json()['results'])   # noqa: E731
    assert ids('') == sorted([a, b]) and ids('?status=open') == [a] and ids('?status=lost') == [b]
    assert ids('?owner=me') == [a] and ids('?owner=none') == [b] and ids('?owner=sal') == [a]
    assert ids('?q=raipur') == [b] and ids('?q=9876500001') == [a] and ids('?q=nothing') == []
    c.patch(f'{LEADS}{a}/', {'follow_up_on': '2020-01-01'}, format='json')
    assert ids('?due=1') == [a]                                          # the lost one is no longer "due"


def test_creating_by_hand_sets_the_owner_and_validates(sales):
    c = bearer(sales)
    r = c.post(LEADS, {'school_name': 'Gamma', 'phone': '9876500003', 'source': 'event', 'notes': 'Met at the fair'}, format='json')
    assert r.status_code == 201 and r.json()['owner'] == 'sal' and r.json()['source'] == 'event'
    assert r.json()['activities'][0]['body'] == 'Met at the fair'
    for bad in ({'school_name': ''}, {'school_name': 'x', 'phone': '1'}, {'school_name': 'x', 'source': 'zzz'},
                {'school_name': 'x', 'follow_up_on': 'tomorrow'}):
        assert c.post(LEADS, bad, format='json').status_code == 400


def test_changing_status_is_logged_and_lost_needs_a_reason(sales, owner):
    c = bearer(sales)
    lid = c.post(LEADS, {'school_name': 'Delta'}, format='json').json()['id']
    r = c.patch(f'{LEADS}{lid}/', {'status': 'demo_booked'}, format='json')
    assert r.status_code == 200 and r.json()['status'] == 'demo_booked'
    assert LeadActivity.objects.filter(lead_id=lid, kind='status').get().body == 'new → demo_booked'
    assert c.patch(f'{LEADS}{lid}/', {'status': 'lost'}, format='json').status_code == 400
    assert c.patch(f'{LEADS}{lid}/', {'status': 'nonsense'}, format='json').status_code == 400
    lost = c.patch(f'{LEADS}{lid}/', {'status': 'lost', 'lost_reason': 'Too expensive'}, format='json').json()
    assert lost['status'] == 'lost' and lost['lost_reason'] == 'Too expensive'
    assert c.patch(f'{LEADS}999999/', {'status': 'new'}, format='json').status_code == 404


def test_a_lead_can_only_be_given_to_the_team(sales):
    c = bearer(sales)
    lid = c.post(LEADS, {'school_name': 'Eps'}, format='json').json()['id']
    assert c.patch(f'{LEADS}{lid}/', {'owner': 'nobody'}, format='json').status_code == 400
    assert c.patch(f'{LEADS}{lid}/', {'owner': 'sal'}, format='json').json()['owner'] == 'sal'


def test_a_call_counts_as_contact_and_a_note_does_not(sales):
    c = bearer(sales)
    web_form()
    lid = Lead.objects.get().pk
    assert c.post(f'{LEADS}{lid}/activities/', {'kind': 'note', 'body': 'Looked at the website.'}, format='json').status_code == 201
    lead = Lead.objects.get()
    assert lead.status == 'new' and lead.last_contacted_at is None
    r = c.post(f'{LEADS}{lid}/activities/', {'kind': 'call', 'body': 'Spoke to the principal; wants a demo.'}, format='json')
    assert r.status_code == 201 and r.json()['status'] == 'contacted' and r.json()['last_contacted_at']
    assert [a['kind'] for a in r.json()['activities']] == ['web', 'email', 'note', 'call']
    for bad in ('', ' ', 'x' * 3001):
        assert c.post(f'{LEADS}{lid}/activities/', {'body': bad}, format='json').status_code == 400


def test_converting_links_the_school_and_marks_it_won(sales, org_a):
    c = bearer(sales)
    lid = c.post(LEADS, {'school_name': 'Zeta'}, format='json').json()['id']
    r = c.post(f'{LEADS}{lid}/convert/', {'school_id': str(org_a.id)}, format='json')
    assert r.status_code == 200 and r.json()['status'] == 'won' and r.json()['school_id'] == str(org_a.id)
    assert c.post(f'{LEADS}{lid}/convert/', {'school_id': 'nope'}, format='json').status_code == 404


# ------------------------------------------------------------------ funnel and trials


def test_the_funnel_counts_leads_win_rate_and_follow_ups(owner, sales):
    c = bearer(sales)
    ids = [c.post(LEADS, {'school_name': f'L{i}'}, format='json').json()['id'] for i in range(4)]
    c.patch(f'{LEADS}{ids[0]}/', {'status': 'won'}, format='json')
    c.patch(f'{LEADS}{ids[1]}/', {'status': 'lost', 'lost_reason': 'x'}, format='json')
    c.patch(f'{LEADS}{ids[2]}/', {'follow_up_on': '2020-01-01'}, format='json')
    body = bearer(owner).get('/platform/funnel/').json()['leads']
    assert body['total'] == 4 and body['by_status']['won'] == 1 and body['by_status']['lost'] == 1
    assert body['win_rate_percent'] == 50 and body['follow_ups_due'] == 1


def test_the_funnel_is_for_sales_the_analyst_and_the_owner_only(owner):
    for role, ok in (('sales', True), ('analyst', True), ('support', False), ('accounts', False)):
        assert (bearer(make_member(role, f'{role}-fn')).get('/platform/funnel/').status_code == 200) is ok, role
    assert bearer(owner).get('/platform/funnel/').status_code == 200


def test_onboarding_steps_and_stuck_schools(owner, org_a):
    from tests.bugfix.money_helpers import make_fee
    make_fee(org_a)                                                    # a school with a student
    old = Organization.objects.create(name='Sleepy School', slug='sleepy', email='s@k.test', city='Korba')
    Organization.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=20))
    body = bearer(owner).get('/platform/funnel/').json()
    steps = {s['step']: s for s in body['onboarding']}
    assert steps['signed_up']['schools'] >= 2 and steps['students']['schools'] >= 1
    assert [s['step'] for s in body['onboarding']] == ['signed_up', 'students', 'attendance', 'first_fee', 'parents']
    assert 'Sleepy School' in [s['name'] for s in body['stuck']] and org_a.name not in [s['name'] for s in body['stuck']]


def trial(name, slug, days_left, status='trial'):
    org = Organization.objects.create(name=name, slug=slug, email=f'{slug}@k.test')
    plan = SubscriptionPlan.objects.first() or SubscriptionPlan.objects.create(name='Std', slug='std', price=0)
    today = timezone.localdate()
    Subscription.objects.create(organization=org, plan=plan, status=status, start_date=today, end_date=today + timedelta(days=365),
                                trial_end_date=today + timedelta(days=days_left))
    return org


def test_trials_are_listed_soonest_first_with_days_left(owner, sales):
    trial('Later', 'later', 20)
    trial('Sooner', 'sooner', 2)
    trial('Paying', 'paying', 5, status='active')
    rows = bearer(sales).get('/platform/trials/').json()['results']
    assert [r['name'] for r in rows] == ['Sooner', 'Later'] and rows[0]['days_left'] == 2
    assert make_member('support', 'sx') and bearer(make_member('support', 'sy')).get('/platform/trials/').status_code == 403


def test_a_trial_can_be_extended_but_only_within_limits_and_it_is_logged_in_the_schools_log(sales):
    org = trial('Sooner', 'sooner', 2)
    c = bearer(sales)
    r = c.post(f'/platform/trials/{org.id}/extend/', {'days': 7}, format='json')
    assert r.status_code == 200 and r.json()['trial_end'] == str(timezone.localdate() + timedelta(days=9))
    for bad in (0, 31, 'x', None):
        assert c.post(f'/platform/trials/{org.id}/extend/', {'days': bad}, format='json').status_code == 400
    paying = trial('Paying', 'paying', 5, status='active')
    assert c.post(f'/platform/trials/{paying.id}/extend/', {'days': 5}, format='json').status_code == 400
    log = AuditLog.objects.filter(organization=org, action='update').latest('created_at')
    assert log.changes['extra']['extended_days'] == 7 and log.changes['extra']['platform_user'] == 'sal'
    assert bearer(make_member('accounts', 'acc')).post(f'/platform/trials/{org.id}/extend/', {'days': 5}, format='json').status_code == 403


def test_an_expired_trial_comes_back_when_extended(sales):
    org = trial('Late', 'late', -3, status='expired')
    bearer(sales).post(f'/platform/trials/{org.id}/extend/', {'days': 10}, format='json')
    sub = Subscription.objects.get(organization=org)
    assert sub.status == 'trial' and sub.trial_end_date == timezone.localdate() + timedelta(days=10)


def test_a_hindi_visitor_goes_back_to_the_hindi_page_and_nowhere_else(settings):
    settings.FRONTEND_URL = 'https://kaksha.test'
    post = lambda data: APIClient().post(FORM, data, REMOTE_ADDR='8.8.8.8')    # noqa: E731
    ok = post({'school_name': 'हिंदी स्कूल', 'phone': '9876500099', 'return': '/hi/'})
    assert ok.status_code == 303 and ok['Location'] == 'https://kaksha.test/hi/#call-thanks'
    bad = post({'school_name': 'X', 'phone': '12', 'return': '/hi/'})
    assert bad['Location'] == 'https://kaksha.test/hi/#call-error'
    for evil in ('https://evil.example/', '//evil.example', '/admin/', '/hi/../x'):
        r = post({'school_name': 'Evil', 'phone': '9876500098', 'return': evil})
        assert r['Location'] == 'https://kaksha.test/#call-thanks', evil     # always the English page
