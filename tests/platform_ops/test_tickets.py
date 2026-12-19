"""Support tickets: the school asks, the team answers, notes stay inside."""
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from platform_ops import tickets as rules
from platform_ops.models import Ticket, TicketMessage
from tenants.models import AuditLog
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
SCHOOL, TEAM = '/support/tickets/', '/platform/tickets/'


def ask(client, subject='Fee report shows wrong total', body='The class 5 total is off by 200.', **kw):
    return client.post(SCHOOL, {'subject': subject, 'body': body, **kw}, format='json')


@pytest.fixture(autouse=True)
def email(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.FRONTEND_URL = 'https://kaksha.test'


@pytest.fixture
def support():
    return make_member('support', 'sue')


# ------------------------------------------------------------------ the school's side


def test_a_school_admin_opens_a_ticket_and_sees_it(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = ask(admin, category='bug')
    assert r.status_code == 201
    body = r.json()
    assert body['number'] == f'T-{body["id"]:05d}' and body['status'] == 'open' and body['category'] == 'bug'
    assert [m['kind'] for m in body['messages']] == ['school']
    t = Ticket.objects.get()
    assert t.organization == org_a and t.requester == admin.user and t.requester_email == admin.user.email
    assert t.due_at and abs((t.due_at - t.created_at) - timedelta(hours=24)) < timedelta(seconds=5)
    assert admin.get(SCHOOL).json()['results'][0]['subject'] == 'Fee report shows wrong total'
    assert AuditLog.objects.filter(organization=org_a, model_name='platform_ops.Ticket', action='create').exists()


@pytest.mark.parametrize('payload,field', [({'subject': '', 'body': 'x'}, 'subject'), ({'subject': 'x' * 201, 'body': 'x'}, 'subject'),
                                            ({'subject': 'ok', 'body': '  '}, 'body'), ({'subject': 'ok', 'body': 'x' * 5001}, 'body')])
def test_a_ticket_needs_a_short_title_and_a_message(org_a, make_client, payload, field):
    r = make_client(org_a, 'school_admin').post(SCHOOL, payload, format='json')
    assert r.status_code == 400 and field in r.json() and Ticket.objects.count() == 0


def test_an_unknown_category_falls_back_to_question(org_a, make_client):
    assert ask(make_client(org_a, 'school_admin'), category='nonsense').json()['category'] == 'question'


def test_only_school_administrators_can_use_it(org_a, make_client, anon_client):
    for role in ('school_staff', 'parent', 'student', 'clerk', 'accountant'):
        c = make_client(org_a, role)
        assert c.get(SCHOOL).status_code == 403 and ask(c).status_code == 403, role
    assert anon_client.get(SCHOOL).status_code in (401, 403)
    assert bearer(make_member('support', 'x1')).get(SCHOOL).status_code == 403          # company staff use /platform/


def test_a_school_never_sees_another_schools_tickets(org_a, org_b, make_client):
    a, b = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    tid = ask(a).json()['id']
    assert b.get(SCHOOL).json()['results'] == []
    assert b.get(f'{SCHOOL}{tid}/').status_code == 404
    assert b.post(f'{SCHOOL}{tid}/reply/', {'body': 'hi'}, format='json').status_code == 404


def test_the_school_sees_staff_replies_as_kaksha_support_and_never_internal_notes(org_a, make_client, support):
    admin = make_client(org_a, 'school_admin')
    tid = ask(admin).json()['id']
    team = bearer(support)
    team.post(f'{TEAM}{tid}/messages/', {'body': 'Looking into it.'}, format='json')
    team.post(f'{TEAM}{tid}/messages/', {'body': 'Probably the rounding bug, ask Ravi.', 'kind': 'note'}, format='json')
    thread = admin.get(f'{SCHOOL}{tid}/').json()['messages']
    assert [m['body'] for m in thread] == ['The class 5 total is off by 200.', 'Looking into it.']
    assert thread[1]['author'] == 'Kaksha support' and 'sue' not in str(thread).lower()


def test_a_school_reply_reopens_a_waiting_or_solved_ticket_but_not_a_closed_one(org_a, make_client, support):
    admin = make_client(org_a, 'school_admin')
    tid = ask(admin).json()['id']
    team = bearer(support)
    team.post(f'{TEAM}{tid}/messages/', {'body': 'Please send a screenshot.'}, format='json')
    assert Ticket.objects.get().status == 'pending'
    assert admin.post(f'{SCHOOL}{tid}/reply/', {'body': 'Here it is.'}, format='json').json()['status'] == 'open'
    team.patch(f'{TEAM}{tid}/', {'status': 'solved'}, format='json')
    assert admin.post(f'{SCHOOL}{tid}/reply/', {'body': 'Still wrong.'}, format='json').json()['status'] == 'open'
    team.patch(f'{TEAM}{tid}/', {'status': 'closed'}, format='json')
    r = admin.post(f'{SCHOOL}{tid}/reply/', {'body': 'one more'}, format='json')
    assert r.status_code == 400 and 'closed' in r.json()['detail']
    assert admin.post(f'{SCHOOL}{tid}/reply/', {'body': ' '}, format='json').status_code in (400,)


def test_a_school_cannot_pile_up_endless_open_requests(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    for _ in range(rules.MAX_ACTIVE_PER_SCHOOL):
        Ticket.objects.create(organization=org_a, subject='x', requester=admin.user)
    assert ask(admin).status_code == 429


# ------------------------------------------------------------------ the team's side


def test_only_support_and_the_owner_can_work_tickets(owner, org_a, make_client):
    ask(make_client(org_a, 'school_admin'))
    tid = Ticket.objects.get().pk
    for role in ('sales', 'accounts', 'analyst'):
        c = bearer(make_member(role, f'{role}-t'))
        assert c.get(TEAM).status_code == 403 and c.get(f'{TEAM}{tid}/').status_code == 403
        assert c.post(f'{TEAM}{tid}/messages/', {'body': 'x'}, format='json').status_code == 403
    for c in (bearer(owner), bearer(make_member('support', 'sue2'))):
        assert c.get(TEAM).status_code == 200 and c.get(f'{TEAM}{tid}/').status_code == 200
    assert make_client(org_a, 'school_admin').get(TEAM).status_code == 403


def test_the_list_filters_by_status_priority_assignee_school_and_text(org_a, org_b, make_client, support):
    a, b = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    t1 = ask(a, subject='Fee total wrong').json()['id']
    t2 = ask(b, subject='Cannot print id cards').json()['id']
    c = bearer(support)
    c.patch(f'{TEAM}{t1}/', {'priority': 'urgent', 'assignee': 'sue'}, format='json')
    c.patch(f'{TEAM}{t2}/', {'status': 'solved'}, format='json')
    ids = lambda qs: sorted(r['id'] for r in c.get(TEAM + qs).json()['results'])   # noqa: E731
    assert ids('') == sorted([t1, t2]) and ids('?status=active') == [t1] and ids('?status=solved') == [t2]
    assert ids('?priority=urgent') == [t1] and ids('?assignee=me') == [t1] and ids('?assignee=none') == [t2]
    assert ids('?assignee=sue') == [t1] and ids(f'?school={org_b.id}') == [t2]
    assert ids('?q=id cards') == [t2] and ids(f'?q=T-{t1:05d}') == [t1] and ids(f'?q=#{t1}') == [t1]
    assert ids('?q=' + org_a.name.split()[0]) and ids('?q=nothing-like-this') == []


def test_detail_shows_notes_and_the_requester_to_the_team(org_a, make_client, support):
    admin = make_client(org_a, 'school_admin')
    tid = ask(admin).json()['id']
    c = bearer(support)
    c.post(f'{TEAM}{tid}/messages/', {'body': 'internal only', 'kind': 'note'}, format='json')
    body = c.get(f'{TEAM}{tid}/').json()
    assert [m['kind'] for m in body['messages']] == ['school', 'note'] and body['requester_email'] == admin.user.email
    assert body['school'] == org_a.name and c.get(f'{TEAM}999999/').status_code == 404


def test_change_status_priority_and_assignee_with_validation_and_an_audit_row(org_a, make_client, support, owner):
    ask(make_client(org_a, 'school_admin'))
    tid = Ticket.objects.get().pk
    c = bearer(support)
    r = c.patch(f'{TEAM}{tid}/', {'status': 'pending', 'priority': 'high', 'assignee': 'boss'}, format='json')
    assert r.status_code == 200 and r.json()['assignee'] == 'boss' and r.json()['priority'] == 'high'
    t = Ticket.objects.get()
    assert abs((t.due_at - t.created_at) - timedelta(hours=8)) < timedelta(seconds=5)             # high: 8 hours
    for bad in ({'status': 'x'}, {'priority': 'x'}, {'assignee': 'nobody'}):
        assert c.patch(f'{TEAM}{tid}/', bad, format='json').status_code == 400
    assert c.patch(f'{TEAM}{tid}/', {'assignee': None}, format='json').json()['assignee'] is None
    c.patch(f'{TEAM}{tid}/', {'status': 'closed'}, format='json')
    assert Ticket.objects.get().closed_at is not None
    log = AuditLog.objects.filter(organization=org_a, model_name='platform_ops.Ticket', action='update').first()
    assert log.changes['extra']['platform_user'] == 'sue'


def test_a_school_user_cannot_be_given_a_ticket(org_a, make_client, support):
    ask(make_client(org_a, 'school_admin'))
    school_user = make_client(org_a, 'school_staff').user
    r = bearer(support).patch(f'{TEAM}{Ticket.objects.get().pk}/', {'assignee': school_user.username}, format='json')
    assert r.status_code == 400


def test_a_reply_goes_to_the_school_by_email_sets_first_response_and_waits_for_them(org_a, make_client, support):
    admin = make_client(org_a, 'school_admin')
    tid = ask(admin).json()['id']
    r = bearer(support).post(f'{TEAM}{tid}/messages/', {'body': 'We fixed it. Please check.'}, format='json')
    assert r.status_code == 201 and r.json()['status'] == 'pending'
    t = Ticket.objects.get()
    assert t.first_response_at is not None
    assert len(mail.outbox) == 1 and mail.outbox[0].to == [admin.user.email]
    assert 'We fixed it' in mail.outbox[0].body and 'https://kaksha.test/admin/support' in mail.outbox[0].body


def test_a_note_sends_no_email_and_changes_nothing(org_a, make_client, support):
    tid = ask(make_client(org_a, 'school_admin')).json()['id']
    bearer(support).post(f'{TEAM}{tid}/messages/', {'body': 'ask Ravi', 'kind': 'note'}, format='json')
    t = Ticket.objects.get()
    assert t.status == 'open' and t.first_response_at is None and mail.outbox == []
    assert bearer(support).post(f'{TEAM}{tid}/messages/', {'body': ' '}, format='json').status_code == 400


def test_overdue_means_no_first_answer_and_past_the_due_time(org_a, make_client, support):
    tid = ask(make_client(org_a, 'school_admin')).json()['id']
    c = bearer(support)
    assert c.get(f'{TEAM}{tid}/').json()['overdue'] is False
    Ticket.objects.update(due_at=timezone.now() - timedelta(hours=1))
    assert c.get(f'{TEAM}{tid}/').json()['overdue'] is True
    c.post(f'{TEAM}{tid}/messages/', {'body': 'on it'}, format='json')
    assert c.get(f'{TEAM}{tid}/').json()['overdue'] is False


def test_assignable_people_are_the_owner_and_active_team(owner, support):
    inactive = make_member('sales', 'gone')
    inactive.platform_member.is_active = False
    inactive.platform_member.save()
    names = [p['username'] for p in bearer(support).get(TEAM + 'assignees/').json()['results']]
    assert 'boss' in names and 'sue' in names and 'gone' not in names


def test_the_overview_counts_tickets_for_support_and_the_owner_only(owner, org_a, make_client, support):
    ask(make_client(org_a, 'school_admin'))
    ask(make_client(org_a, 'school_admin'), subject='second')
    bearer(support).patch(f'{TEAM}{Ticket.objects.first().pk}/', {'assignee': 'sue', 'priority': 'urgent'}, format='json')
    Ticket.objects.update(due_at=timezone.now() - timedelta(hours=1))
    for who in (owner, support):
        block = bearer(who).get('/platform/overview/').json()['tickets']
        assert block['open'] == 2 and block['unassigned'] == 1 and block['overdue'] == 2 and block['urgent'] == 1
    assert 'tickets' not in bearer(make_member('sales', 'sal')).get('/platform/overview/').json()
    assert TicketMessage.objects.count() == 2
