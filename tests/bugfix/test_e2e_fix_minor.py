"""Minor E2E fixes: absence in-app notice, 429 on verify, receipt template defaults, trailing slash,
unknown org slug, absence settings bounds."""
from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone

from academics.models import Attendance, AttendanceSettings
from notifications.models import Notification
from .health_helpers import *  # noqa

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


# ---- absence -> in-app Notification row -----------------------------------------
def _absent(student, section):
    return Attendance.objects.create(student=student, section=section, academic_year=section.academic_year,
                                     date=TODAY, status='absent')


def test_absence_creates_inapp_notification_when_enabled(org_a, make_client):
    section = make_section(org_a)
    kid = make_student(org_a, section)
    parent = parent_client(org_a, make_client, kid)
    other_parent = parent_client(org_a, make_client, make_student(org_a, make_section(org_a)))
    AttendanceSettings.all_objects.create(organization=org_a, notify_parents_on_absent=True)
    att = _absent(kid, section)
    rows = Notification.objects.filter(user=parent.user, event_type='attendance_absent')
    assert rows.count() == 1
    n = rows.get()
    assert kid.full_name in n.body and n.channel == 'in_app' and n.related_object_id == att.id
    assert not Notification.objects.filter(user=other_parent.user).exists()
    # visible in the parent's own notification list
    listing = parent.get('/notifications/notifications/').json()
    items = listing['results'] if isinstance(listing, dict) else listing
    assert any(i['title'] == 'Absence recorded' for i in items)
    # marking it again (update) does not duplicate
    att.remarks = 'x'
    att.save()
    assert rows.count() == 1


def test_absence_no_notification_when_disabled_or_present(org_a, make_client):
    section = make_section(org_a)
    kid = make_student(org_a, section)
    parent = parent_client(org_a, make_client, kid)
    AttendanceSettings.all_objects.create(organization=org_a, notify_parents_on_absent=False)
    _absent(kid, section)
    assert not Notification.objects.filter(user=parent.user).exists()
    AttendanceSettings.all_objects.filter(organization=org_a).update(notify_parents_on_absent=True)
    Attendance.objects.create(student=kid, section=section, academic_year=section.academic_year,
                              date=date(2026, 1, 5), status='present')
    assert not Notification.objects.filter(user=parent.user).exists()


def test_absence_notification_respects_user_preference(org_a, make_client):
    from notifications.models import NotificationPreference
    section = make_section(org_a)
    kid = make_student(org_a, section)
    parent = parent_client(org_a, make_client, kid)
    NotificationPreference.objects.update_or_create(user=parent.user, defaults={'in_app_enabled': False})
    AttendanceSettings.all_objects.create(organization=org_a, notify_parents_on_absent=True)
    _absent(kid, section)
    assert not Notification.objects.filter(user=parent.user).exists()


# ---- public verify rate limit -> 429 ----------------------------------------------
def test_compliance_verify_rate_limit_is_429():
    from rest_framework.test import APIClient
    c = APIClient()
    codes = [c.get('/compliance/verify/?org=x&number=y').status_code for _ in range(32)]
    assert codes[:30].count(429) == 0 and codes[30] == 429 and codes[31] == 429
    assert c.get('/compliance/verify/?org=x&number=y')['Retry-After']


# ---- receipt template ----------------------------------------------------------------
def test_blank_numbering_prefix_means_default(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    assert admin.put('/fees/receipt-template/', {'numbering_prefix': 'SV'}, format='json').json()['numbering_prefix'] == 'SV'
    r = admin.patch('/fees/receipt-template/', {'numbering_prefix': ''}, format='json')
    assert r.status_code == 200 and r.json()['numbering_prefix'] == 'RCP'
    assert admin.patch('/fees/receipt-template/', {'numbering_prefix': 'bad prefix!'}, format='json').status_code == 400


def test_receipt_breakdown_default_without_template_row(org_a):
    from fees import pdf_generator
    from fees.models_heads import ReceiptTemplate
    assert not ReceiptTemplate.all_objects.filter(organization=org_a).exists()
    ctx = dict(receipt_number='R1', date=date.today(), student='A', admission_number='1', grade_section='5A',
               fee_type='Lab', head_name='Lab Kit', net=Decimal('100'), tax=Decimal('18'), gst_percent=Decimal('18'),
               discount=None, amount=Decimal('118'), method='cash', transaction_id='', late_fee=None,
               balance=Decimal('0'), remarks='')
    seen = {}
    orig = pdf_generator.Table

    class Spy(orig):
        def __init__(self, data, *a, **k):
            seen.setdefault('rows', data)
            super().__init__(data, *a, **k)
    pdf_generator.Table = Spy
    try:
        assert pdf_generator.render_receipt(ctx, org_a, None).startswith(b'%PDF')
    finally:
        pdf_generator.Table = orig
    labels = [r[0] for r in seen.get('rows', [])]
    assert 'Fee head' in labels and any(str(l).startswith('GST @') for l in labels)


# ---- absence settings ---------------------------------------------------------------------
@pytest.mark.parametrize('bad', [0, -1])
def test_absence_settings_lookback_must_be_positive(org_a, make_client, bad):
    admin = make_client(org_a, 'school_admin')
    r = admin.put('/report-tools/absentee/settings/', {'lookback_days': bad}, format='json')
    assert r.status_code == 400
    assert admin.put('/report-tools/absentee/settings/', {'lookback_days': 14}, format='json').status_code == 200


# ---- trailing slash --------------------------------------------------------------------------
def test_post_without_trailing_slash_reaches_the_view(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    body = {'entity': 'students', 'columns': ['name']}
    ok = admin.post('/report-tools/custom-lists/preview/', body, format='json')
    assert ok.status_code == 200
    r = admin.post('/report-tools/custom-lists/preview', body, format='json')
    assert r.status_code == 200 and r.json() == ok.json()
    assert admin.post('/report-tools/nope/at-all', body, format='json').status_code == 404


# ---- unknown X-Org-Slug ------------------------------------------------------------------------
def test_unknown_org_slug_is_404_for_authenticated_users(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    admin.credentials(HTTP_AUTHORIZATION=admin._credentials['HTTP_AUTHORIZATION'], HTTP_X_ORG_SLUG='no-such-school')
    r = admin.get('/academics/subjects/')
    assert r.status_code == 404 and r.json()['code'] == 'unknown_organization'


def test_unknown_org_slug_does_not_break_public_or_super_admin(org_a, make_client):
    from rest_framework.test import APIClient
    anon = APIClient()
    assert anon.get('/health/', HTTP_X_ORG_SLUG='no-such-school').status_code == 200
    sa = make_client(org_a, 'super_admin')
    sa.credentials(HTTP_AUTHORIZATION=sa._credentials['HTTP_AUTHORIZATION'], HTTP_X_ORG_SLUG='no-such-school')
    assert sa.get('/tenants/organizations/').status_code != 404
    # known slug still fine, and no header still uses the user's own school (mobile)
    admin = make_client(org_a, 'school_admin')
    assert admin.get('/academics/subjects/').status_code == 200
    admin.credentials(HTTP_AUTHORIZATION=admin._credentials['HTTP_AUTHORIZATION'])
    assert admin.get('/academics/subjects/').status_code == 200
