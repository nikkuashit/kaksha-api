"""H5 (chronic summary feature gate, banners in a group_admin context) and H9 (NaN / Infinity parameters)."""
import pytest

from tenants.features import FEATURE_KEYS
from tenants.models import Subscription, SubscriptionPlan
from tests.groups.conftest import client_for, g1, g1a, g1b, make_group_user, group_client  # noqa: F401

pytestmark = pytest.mark.django_db
CHRONIC = '/report-tools/chronic-summary/'
BANNERS = '/report-tools/banners/'


def _no_reports_plan(org):
    feats = {k: True for k in FEATURE_KEYS}
    feats['reports'] = False
    plan = SubscriptionPlan.objects.create(name='NoReports', slug='no-reports', price=0, features=feats)
    Subscription.objects.create(organization=org, plan=plan, status='active',
                                start_date='2026-01-01', end_date='2099-12-31')


def test_chronic_summary_needs_reports_feature(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    assert admin.get(CHRONIC).status_code == 200
    _no_reports_plan(org_a)
    assert admin.get(CHRONIC).status_code == 403


def test_banner_viewset_works_for_group_admin_acting_in_school(g1, g1a, g1b, group_client):
    gc = group_client(g1, 'owner', slug='g1a')
    r = gc.post(BANNERS, {'message': 'Hello', 'level': 'info'}, format='json')
    assert r.status_code == 201, r.content
    assert r.json()['id']
    assert len(gc.get(BANNERS).json()) == 1
    assert len(gc.get('/report-tools/banners-active/').json()['results']) == 1
    # a different member school of the group has none of it
    other = client_for(gc.user, 'g1b')
    assert other.get(BANNERS).json() == []


def test_banner_requires_same_tenant_and_school_admin(org_a, org_b, make_client):
    teacher = make_client(org_a, 'school_staff')
    assert teacher.get(BANNERS).status_code == 403
    admin = make_client(org_a, 'school_admin')
    assert admin.post(BANNERS, {'message': 'x', 'level': 'info'}, format='json').status_code == 201
    assert make_client(org_a, 'school_admin', header_org=org_b).get(BANNERS).status_code == 403
    sa = make_client(org_a, 'super_admin')
    assert sa.post(BANNERS, {'message': 'p', 'level': 'info', 'scope': 'platform'}, format='json').status_code == 201


@pytest.mark.parametrize('bad', ['NaN', 'nan', 'Infinity', '-Infinity', 'inf', 'sNaN'])
def test_nan_inf_threshold_is_400_not_500(org_a, make_client, bad):
    admin = make_client(org_a, 'school_admin')
    for url in ('/report-tools/absentee/',):
        r = admin.get(f'{url}?threshold_percent={bad}')
        assert r.status_code in (400, 404), (url, r.status_code)
    from report_tools import absence
    for cast in (__import__('decimal').Decimal, float):
        with pytest.raises(absence.ReportParamError):
            absence._num(bad, 'threshold_percent', cast, 0, 100)
    assert absence._num('12.5', 'threshold_percent', __import__('decimal').Decimal, 0, 100) == 12.5
    with pytest.raises(absence.ReportParamError):
        absence._num('101', 'x', int, 0, 100)


def test_other_threshold_endpoints_reject_nan(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = admin.get('/academics/attendance/chronic-absence/?threshold_percent=NaN')
    assert r.status_code == 400


def test_get_settings_create_survives_a_concurrent_first_insert(org_a, monkeypatch):
    """3.8b: the row appears between the read and the insert (another request won): no IntegrityError."""
    from report_tools import absence
    from report_tools.models import AbsenceReportSettings
    real_filter = AbsenceReportSettings.all_objects.filter
    state = {'n': 0}

    class FakeQS:
        def first(self):
            return None

    def racing_filter(*a, **k):
        state['n'] += 1
        if state['n'] == 1:
            AbsenceReportSettings.all_objects.create(organization=org_a, chronic_days=9)  # the other request
            return FakeQS()
        return real_filter(*a, **k)

    monkeypatch.setattr(AbsenceReportSettings.all_objects, 'filter', racing_filter)
    row = absence.get_settings(org_a, create=True)
    assert row.pk and row.chronic_days == 9
    assert AbsenceReportSettings.all_objects.filter(organization=org_a).count() == 1


def test_settings_put_twice_is_fine(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    for days in (7, 8):
        r = admin.put('/report-tools/absentee/settings/', {'chronic_days': days}, format='json')
        assert r.status_code == 200 and r.json()['chronic_days'] == days
