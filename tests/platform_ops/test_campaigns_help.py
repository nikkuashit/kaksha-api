"""Campaigns (preview, one confirmed send, opt-out) and the knowledge base."""
import re

import pytest
from django.core import mail
from rest_framework.test import APIClient

from platform_ops.models import Article, Campaign, CampaignOptOut
from tenants.models import AuditLog
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
C = '/platform/campaigns/'
A = '/platform/articles/'


@pytest.fixture(autouse=True)
def email(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'


def draft(client, **kw):
    body = {'name': 'Diwali', 'subject': 'Holiday notice', 'body': 'Hello schools', 'audience': 'all', **kw}
    return client.post(C, body, format='json')


@pytest.fixture
def admin_a(org_a, make_client):
    make_client(org_a, 'school_admin')          # creates the admin user and profile
    return org_a


# ------------------------------------------------------------------ campaigns


def test_sales_and_owner_write_drafts_others_cannot(owner):
    assert draft(bearer(owner)).status_code == 201
    assert draft(bearer(make_member('sales', 's1'))).status_code == 201
    for role in ('accounts', 'support', 'analyst'):
        assert draft(bearer(make_member(role, f'x-{role}'))).status_code == 403, role
    assert bearer(make_member('sales', 's2')).get(C).status_code == 200


def test_draft_needs_name_subject_body_and_a_known_audience(owner):
    r = draft(bearer(owner), name='', audience='everyone')
    assert r.status_code == 400 and 'name' in r.json() and 'audience' in r.json()


def test_preview_shows_count_masked_sample_and_the_unsubscribe_footer(owner, admin_a):
    c = Campaign.objects.get(pk=draft(bearer(owner)).json()['id'])
    body = bearer(owner).get(f'{C}{c.pk}/preview/').json()
    assert body['count'] >= 1 and all('*' in s for s in body['sample'])
    assert 'To stop these announcements' in body['text'] and 'Hello schools' in body['text']


def test_sending_needs_confirmation_then_emails_each_admin_once_and_refuses_a_second_send(owner, admin_a):
    cid = draft(bearer(owner)).json()['id']
    assert bearer(owner).post(f'{C}{cid}/send/', {}, format='json').status_code == 400 and not mail.outbox
    r = bearer(owner).post(f'{C}{cid}/send/', {'confirm': True}, format='json')
    assert r.status_code == 200 and r.json()['status'] == 'sent' and r.json()['sent_count'] == len(mail.outbox) >= 1
    assert re.search(r'/platform/unsubscribe/\S+/', mail.outbox[0].body)
    before = len(mail.outbox)
    assert bearer(owner).post(f'{C}{cid}/send/', {'confirm': True}, format='json').status_code == 400
    assert len(mail.outbox) == before
    assert AuditLog.objects.filter(model_name='platform_ops.Campaign', action='update').exists()
    assert bearer(owner).patch(f'{C}{cid}/', {'name': 'x'}, format='json').status_code == 400


def test_unsubscribe_needs_a_post_and_then_that_address_is_skipped(owner, admin_a):
    cid = draft(bearer(owner)).json()['id']
    bearer(owner).post(f'{C}{cid}/send/', {'confirm': True}, format='json')
    link = re.search(r'(/platform/unsubscribe/\S+/)', mail.outbox[0].body).group(1)
    anon = APIClient()
    assert 'Stop these emails' in anon.get(link).content.decode() and not CampaignOptOut.objects.exists()
    assert anon.post(link).status_code == 200 and CampaignOptOut.objects.count() == 1
    assert anon.get('/platform/unsubscribe/not-a-token/').content.decode().count('not valid') == 1
    second = draft(bearer(owner), name='Second').json()['id']
    mail.outbox.clear()
    r = bearer(owner).post(f'{C}{second}/send/', {'confirm': True}, format='json')
    assert r.status_code == 400 and not mail.outbox          # the only admin opted out: nobody left


def test_audience_filters_by_subscription_state(owner, admin_a):
    from tests.platform_ops.test_accounts import paying_school
    sub = paying_school(admin_a, 'cancelled')
    ended = draft(bearer(owner), audience='ended').json()['id']
    active = draft(bearer(owner), audience='active').json()['id']
    assert bearer(owner).get(f'{C}{ended}/preview/').json()['count'] >= 1
    before = bearer(owner).get(f'{C}{active}/preview/').json()['count']
    type(sub).objects.filter(pk=sub.pk).update(status='active')
    assert bearer(owner).get(f'{C}{active}/preview/').json()['count'] == before + 1


def test_drafts_can_be_edited_and_removed(owner):
    cid = draft(bearer(owner)).json()['id']
    assert bearer(owner).patch(f'{C}{cid}/', {'subject': 'New'}, format='json').json()['subject'] == 'New'
    assert bearer(owner).delete(f'{C}{cid}/').status_code == 204 and not Campaign.objects.exists()


# ------------------------------------------------------------------ knowledge base


def make_article(client, **kw):
    return client.post(A, {'title': 'How to take attendance', 'body': 'Open Attendance.', 'published': True, **kw}, format='json')


def test_support_and_owner_write_articles_others_cannot(owner):
    r = make_article(bearer(make_member('support', 'sup')))
    assert r.status_code == 201 and r.json()['slug'] == 'how-to-take-attendance'
    assert make_article(bearer(owner), title='Other').status_code == 201
    for role in ('sales', 'accounts', 'analyst'):
        assert make_article(bearer(make_member(role, f'k-{role}')), title=role).status_code == 403, role


def test_slug_must_be_unique_and_title_body_required(owner):
    make_article(bearer(owner))
    assert make_article(bearer(owner)).status_code == 400
    assert bearer(owner).post(A, {'title': '', 'body': ''}, format='json').status_code == 400


def test_schools_see_only_published_articles_and_can_search(owner, make_client, org_a):
    make_article(bearer(owner))
    make_article(bearer(owner), title='Secret draft', published=False)
    school = make_client(org_a, 'school_admin')
    titles = [a['title'] for a in school.get('/support/help/').json()['results']]
    assert titles == ['How to take attendance']
    assert school.get('/support/help/?q=attendance').json()['results'][0]['slug'] == 'how-to-take-attendance'
    assert school.get('/support/help/how-to-take-attendance/').json()['body'] == 'Open Attendance.'
    assert school.get('/support/help/secret-draft/').status_code == 404
    assert 'body' not in school.get('/support/help/').json()['results'][0]


def test_staff_can_edit_unpublish_and_delete(owner):
    aid = make_article(bearer(owner)).json()['id']
    assert bearer(owner).patch(f'{A}{aid}/', {'published': False}, format='json').json()['published'] is False
    assert bearer(owner).delete(f'{A}{aid}/').status_code == 204 and not Article.objects.exists()


def test_anonymous_cannot_read_help():
    assert APIClient().get('/support/help/').status_code in (401, 403)
