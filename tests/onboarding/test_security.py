import pytest
from rest_framework.throttling import SimpleRateThrottle

from academics.models import AcademicYear, Grade
from tests.bugfix.acad_people_helpers import make_year
from .helpers import BASE, commit_all, upload

ENDPOINTS = [('get', 'datasets/'), ('get', 'template/'), ('get', 'datasets/subjects/template/'), ('get', 'runs/'),
             ('post', 'runs/')]


@pytest.mark.parametrize('role', ['school_staff', 'parent', 'student', 'counsellor', 'clerk', 'accountant', 'nurse', 'driver'])
def test_non_admin_roles_forbidden(org_a, make_client, role):
    admin = make_client(org_a, 'school_admin')
    rid = upload(admin).data['id']
    c = make_client(org_a, role)
    for method, url in ENDPOINTS:
        assert getattr(c, method)(BASE + url).status_code == 403, (role, url)
    assert c.get(f'{BASE}runs/{rid}/').status_code == 403
    assert c.post(f'{BASE}runs/{rid}/commit/', {}, format='json').status_code == 403
    assert c.get(f'{BASE}runs/{rid}/errors/').status_code == 403
    assert c.delete(f'{BASE}runs/{rid}/').status_code == 403


def test_anonymous_rejected(org_a):
    from rest_framework.test import APIClient
    assert APIClient().get(BASE + 'datasets/').status_code in (401, 403)


def test_super_admin_must_select_school(org_a, make_client):
    c = make_client(org_a, 'super_admin')
    c.credentials(HTTP_AUTHORIZATION=c._credentials['HTTP_AUTHORIZATION'])   # drop X-Org-Slug
    assert c.get(BASE + 'datasets/').status_code in (400, 403)


def test_super_admin_with_school_selected_works(org_a, make_client):
    c = make_client(org_a, 'super_admin')
    assert c.get(BASE + 'datasets/').status_code == 200


def test_tenant_isolation_runs(org_a, org_b, make_client):
    a, b = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    rid = upload(a).data['id']
    for method, tail in [('get', ''), ('get', 'errors/'), ('delete', ''), ('post', 'commit/')]:
        r = getattr(b, method)(f'{BASE}runs/{rid}/{tail}', **({'data': {}, 'format': 'json'} if method == 'post' else {}))
        assert r.status_code == 404, (method, tail)
    assert b.get(BASE + 'runs/').data['count'] == 0
    # admin of A pointing the header at B is refused
    sneaky = make_client(org_a, 'school_admin', header_org=org_b)
    assert sneaky.get(BASE + 'datasets/').status_code == 403
    assert sneaky.post(f'{BASE}runs/{rid}/commit/', {}, format='json').status_code == 403


def test_commit_never_writes_into_another_school(org_a, org_b, make_client):
    a, b = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    commit_all(a, upload(a).data['id'])
    assert not AcademicYear.all_objects.filter(organization=org_b).exists()
    # B uploads classes naming A's year: not visible to B
    from .helpers import CLASS_COLS
    r = upload(b, {'Classes and Sections': (CLASS_COLS, [['2025-26', 'Class 5', '', 'A', '', '', '']])})
    assert 'was not found' in r.data['issues'][0]['errors'][0]['message']
    # B's subject codes do not collide with / update A's
    from academics.models import Subject
    from .helpers import SUBJECT_COLS
    commit_all(b, upload(b, {'Subjects': (SUBJECT_COLS, [['MATH', 'B Maths', '', '', '']])}).data['id'])
    assert Subject.all_objects.get(organization=org_a, code='MATH').name == 'Mathematics'
    assert Subject.all_objects.get(organization=org_b, code='MATH').name == 'B Maths'


def test_dataset_status_and_lookups_scoped(org_a, org_b, make_client):
    make_year(org_b, 'B-ONLY')
    a = make_client(org_a, 'school_admin')
    by = {d['key']: d for d in a.get(BASE + 'datasets/').data['datasets']}
    assert by['academic_year']['existing_count'] == 0
    from onboarding import registry
    assert 'B-ONLY' not in registry.get('classes_sections').lookup_values(org_a)['years']
    assert 'B-ONLY' in registry.get('classes_sections').lookup_values(org_b)['years']


def test_upload_is_throttled(org_a, make_client, monkeypatch):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, 'onboarding_upload', '2/min')
    c = make_client(org_a, 'school_admin')
    codes = [upload(c).status_code for _ in range(3)]
    assert codes == [201, 201, 429]
