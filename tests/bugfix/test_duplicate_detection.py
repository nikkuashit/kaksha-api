"""FR152: duplicate-student detection (endpoint, admission 409, import warnings)."""
from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from academics import duplicates
from academics.models import Student
from .acad_people_helpers import link, make_parent, make_section, make_student as _make
from .test_student_import import preview, row

CHECK = '/academics/students/check-duplicates/'
ADMISSIONS = '/academics/admissions/'
DOB = date(2015, 3, 4)
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fast_hasher(settings):
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']


def mk(org, section, first, last, dob=DOB, adm=None, status='active'):
    s = _make(org, section, adm=adm)
    Student.all_objects.filter(pk=s.pk).update(first_name=first, last_name=last, date_of_birth=dob, status=status)
    s.refresh_from_db()
    return s


def check(c, **kw):
    body = dict(first_name='Asha', last_name='Verma', date_of_birth='2015-03-04')
    body.update(kw)
    return c.post(CHECK, body, format='json')


def test_normalize_name():
    assert duplicates.normalize_name('  Mr. Ram   KUMAR ') == 'ram kumar'
    assert duplicates.normalize_name('A.B. Singh') == 'ab singh'


def test_exact_high_possible_and_pruning(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    exact = mk(org_a, sec, 'Someone', 'Else', dob=date(2010, 1, 1), adm='ADM-X')
    high = mk(org_a, sec, 'asha', 'VERMA ')
    poss = mk(org_a, sec, 'Aasha', 'Verma')
    mk(org_a, sec, 'Asha', 'Verma', dob=date(2014, 3, 4))      # same name, different DOB: pruned
    mk(org_a, sec, 'Completely', 'Different')                  # same DOB, unrelated name
    r = check(c, admission_number='adm-x')
    assert r.status_code == 200 and r.data['has_duplicates'] is True
    got = {x['id']: x for x in r.data['candidates']}
    assert got[str(exact.id)]['confidence'] == 'exact'
    assert got[str(high.id)]['confidence'] == 'high' and got[str(poss.id)]['confidence'] == 'possible'
    assert len(got) == 3
    assert [x['confidence'] for x in r.data['candidates']] == ['exact', 'high', 'possible']
    assert 'Same name and date of birth' in got[str(high.id)]['reasons']


def test_parent_phone_with_similar_first_name(org_a, make_client):
    c = make_client(org_a, 'school_staff')
    sec = make_section(org_a)
    s = mk(org_a, sec, 'Ashaa', 'Other', dob=date(2012, 1, 1))
    link(s, make_parent(org_a, phone='9876543210'))
    sib = mk(org_a, sec, 'Rohan', 'Other', dob=date(2013, 1, 1))
    link(sib, make_parent(org_a, phone='9876543210'))
    r = check(c, parent_phone='+91 98765 43210')
    ids = [x['id'] for x in r.data['candidates']]
    assert ids == [str(s.id)] and r.data['candidates'][0]['confidence'] == 'possible'   # sibling not flagged


def test_inactive_flagged_and_school_isolation(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    gone = mk(org_a, make_section(org_a), 'Asha', 'Verma', status='dropped')
    mk(org_b, make_section(org_b), 'Asha', 'Verma')
    cand = check(c).data['candidates']
    assert [x['id'] for x in cand] == [str(gone.id)] and cand[0]['active'] is False
    assert check(make_client(org_b, 'school_admin'), first_name='Nobody').data['candidates'] == []


def test_permissions(org_a, make_client, anon_client):
    assert check(make_client(org_a, 'parent')).status_code == 403
    assert check(make_client(org_a, 'student')).status_code == 403
    assert check(anon_client).status_code in (401, 403)
    assert check(make_client(org_a, 'school_admin'), date_of_birth='nope').status_code == 400


def adm_body(section, **kw):
    d = dict(first_name='Asha', last_name='Verma', date_of_birth='2015-03-04', gender='female',
             current_section=str(section.id),
             parents=[dict(first_name='Ram', last_name='Verma', relation='father', phone='9111111111')])
    d.update(kw)
    return d


def test_admission_409_then_confirm(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    existing = mk(org_a, sec, 'Asha', 'Verma')
    r = c.post(ADMISSIONS, adm_body(sec), format='json')
    assert r.status_code == 409 and r.data['code'] == 'possible_duplicate'
    assert r.data['candidates'][0]['id'] == str(existing.id)
    assert Student.all_objects.filter(organization=org_a).count() == 1
    ok = c.post(ADMISSIONS, adm_body(sec, confirm_not_duplicate=True), format='json')
    assert ok.status_code == 201, ok.content
    assert Student.all_objects.filter(organization=org_a).count() == 2


def test_admission_same_admission_number_is_400(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    mk(org_a, sec, 'Other', 'Kid', adm='DUP1')
    r = c.post(ADMISSIONS, adm_body(sec, admission_number='DUP1', confirm_not_duplicate=True), format='json')
    assert r.status_code == 400


def test_admission_without_duplicates_unchanged(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    mk(org_a, sec, 'Zoya', 'Khan')
    assert c.post(ADMISSIONS, adm_body(sec), format='json').status_code == 201


def test_import_preview_warns_and_counts(org_a, make_client):
    from .acad_people_helpers import make_year
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a, year=make_year(org_a), number=5, name='A')
    existing = mk(org_a, sec, 'Asha', 'Verma', adm='OLD1')
    rows = [row(admission_number='N1'),
            row(admission_number='N2', first_name='Brand', last_name='New', date_of_birth='2013-01-01')]
    r = preview(c, rows)
    assert r.status_code == 200, r.content
    assert r.data['summary']['possible_duplicates'] == 1
    msgs = [w['message'] for w in r.data['rows'][0]['warnings']]
    assert f'Possible duplicate of Asha Verma ({existing.admission_number})' in msgs
    assert r.data['rows'][0]['status'] == 'warning' and r.data['rows'][0]['action'] == 'create'
    assert r.data['rows'][1]['warnings'] == [] or all('duplicate' not in w['message'] for w in r.data['rows'][1]['warnings'])
    assert r.data['summary']['valid'] == 2          # warnings only: commit semantics unchanged


def test_import_duplicate_lookup_is_batched(org_a, make_client):
    from .acad_people_helpers import make_year
    c = make_client(org_a, 'school_admin')
    make_section(org_a, year=make_year(org_a), number=5, name='A')
    def n_queries(count):
        rows = [row(admission_number=f'B{i}', first_name=f'Kid{i}', date_of_birth=f'20{10 + i % 5}-01-0{1 + i % 8}')
                for i in range(count)]
        with CaptureQueriesContext(connection) as ctx:
            assert preview(c, rows).status_code == 200
        return len(ctx)
    assert n_queries(30) <= n_queries(2) + 2     # no per-row queries
