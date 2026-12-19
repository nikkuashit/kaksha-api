"""Role-by-field matrix: who sees a guardian's contact details and custody flag, in full, masked or not at all.

If a rule in accounts/field_policy.py changes, this table must change with it, so no role gains a field by accident.
"""
import pytest
from rest_framework.throttling import SimpleRateThrottle

from academics.models import StudentParent
from tenants.models import AuditLog
from tests.bugfix.acad_people_helpers import link, make_parent, make_section, make_student, make_year

pytestmark = pytest.mark.django_db

PHONE, ALT, EMAIL = '9811122233', '9822233344', 'guardian@example.com'
ALL_ROLES = ('school_admin', 'school_staff', 'clerk', 'counsellor', 'accountant', 'nurse', 'parent', 'student', 'driver')

# role -> what /academics/parents/<id>/ and /academics/students/<id>/guardians/ show (None = 403)
PARENT_VIEW = {'school_admin': 'full', 'school_staff': 'masked'}
GUARDIANS_VIEW = {'school_admin': ('full', True), 'school_staff': ('masked', False)}   # (contact, has_custody visible)


@pytest.fixture
def world(org_a):
    student = make_student(org_a, make_section(org_a, year=make_year(org_a)))
    guardian = make_parent(org_a, phone=PHONE, alternate_phone=ALT, email=EMAIL)
    link(student, guardian)
    StudentParent.objects.filter(student=student, parent=guardian).update(has_custody=True, can_pickup=True)
    return student, guardian


def _rows(body):
    return body['results'] if isinstance(body, dict) and 'results' in body else body


def test_parent_record_matrix(org_a, make_client, world):
    _, guardian = world
    for role in ALL_ROLES:
        r = make_client(org_a, role).get(f'/academics/parents/{guardian.id}/')
        want = PARENT_VIEW.get(role)
        if want is None:
            assert r.status_code == 403, role
            continue
        body = r.json()
        assert r.status_code == 200, role
        if want == 'full':
            assert (body['phone'], body['alternate_phone'], body['email']) == (PHONE, ALT, EMAIL) and 'contact_masked' not in body
        else:
            assert body['phone'] == '******2233' and body['alternate_phone'] == '******3344'
            assert body['email'] == 'g***@example.com' and body['contact_masked'] is True
            assert PHONE not in r.content.decode() and EMAIL not in r.content.decode()


def test_parent_list_is_masked_the_same_way(org_a, make_client, world):
    teacher = make_client(org_a, 'school_staff').get('/academics/parents/')
    assert teacher.status_code == 200 and PHONE not in teacher.content.decode()
    assert all(row['contact_masked'] for row in _rows(teacher.json()))
    admin = make_client(org_a, 'school_admin').get('/academics/parents/')
    assert PHONE in admin.content.decode()


def test_guardians_of_a_student_matrix(org_a, make_client, world):
    student, _ = world
    for role in ALL_ROLES:
        r = make_client(org_a, role).get(f'/academics/students/{student.id}/guardians/')
        want = GUARDIANS_VIEW.get(role)
        if want is None:
            assert r.status_code == 403, role
            continue
        contact, custody = want
        row = r.json()['results'][0]
        assert r.status_code == 200, role
        assert (row['phone'] == PHONE) is (contact == 'full'), role
        assert ('has_custody' in row) is custody, role
        assert row['can_pickup'] is True                       # the safety flag a teacher needs is never hidden
        assert row.get('contact_masked', False) is (contact == 'masked'), role


def test_the_gate_pickup_summary_keeps_full_numbers_for_staff(org_a, make_client, world):
    student, _ = world
    r = make_client(org_a, 'school_staff').get(f'/academics/students/{student.id}/pickup-summary/')
    assert r.status_code == 200 and r.json()['authorised'][0]['phone'] == PHONE


def test_a_teacher_cannot_find_a_number_by_searching_for_it(org_a, make_client, world):
    teacher, admin = make_client(org_a, 'school_staff'), make_client(org_a, 'school_admin')
    for term in (PHONE, PHONE[:6], 'guardian@'):
        assert not _rows(teacher.get(f'/academics/parents/?search={term}').json()), term
        assert _rows(admin.get(f'/academics/parents/?search={term}').json()), term
    name = world[1].first_name
    assert _rows(teacher.get(f'/academics/parents/?search={name}').json())          # by name still works


# ------------------------------------------------------------------ reveal


def test_a_teacher_can_reveal_one_guardian_and_it_is_audited_without_the_numbers(org_a, make_client, world):
    _, guardian = world
    r = make_client(org_a, 'school_staff').post(f'/academics/parents/{guardian.id}/reveal-contact/')
    assert r.status_code == 200 and r.json() == {'phone': PHONE, 'alternate_phone': ALT, 'email': EMAIL}
    row = AuditLog.objects.filter(organization=org_a, action='reveal_contact').latest('id')
    assert str(guardian.id) in str(row.changes) and PHONE not in str(row.changes) and EMAIL not in str(row.changes)


def test_other_roles_and_other_schools_cannot_reveal(org_a, org_b, make_client, world):
    _, guardian = world
    for role in ('clerk', 'counsellor', 'accountant', 'nurse', 'parent', 'student', 'driver'):
        assert make_client(org_a, role).post(f'/academics/parents/{guardian.id}/reveal-contact/').status_code == 403, role
    assert make_client(org_b, 'school_staff').post(f'/academics/parents/{guardian.id}/reveal-contact/').status_code in (400, 404)


def test_reveal_is_throttled(org_a, make_client, world, monkeypatch):
    _, guardian = world
    from django.core.cache import cache
    cache.clear()
    monkeypatch.setattr(SimpleRateThrottle, 'THROTTLE_RATES', {**SimpleRateThrottle.THROTTLE_RATES, 'reveal_contact': '2/hour'})
    teacher = make_client(org_a, 'school_staff')
    codes = [teacher.post(f'/academics/parents/{guardian.id}/reveal-contact/').status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    cache.clear()


# ------------------------------------------------------------------ endpoint-gated resources (fees, statutory, categories)


def _reaches(client, url):
    return client.get(url).status_code not in (401, 403)


def test_fee_concessions_statutory_data_and_categories_are_gated_to_exactly_these_roles(org_a, make_client, world):
    from accounts.field_policy import ENDPOINT_GATED
    student, _ = world
    for resource, endpoints in ENDPOINT_GATED.items():
        for url, allowed in endpoints.items():
            url = url.replace('<student>', str(student.id))
            for role in ALL_ROLES:
                got = _reaches(make_client(org_a, role), url)
                assert got is (role in allowed), f'{resource} {url} as {role}: reached={got}'


def test_a_teacher_sees_only_the_categories_of_their_own_sections(org_a, make_client, world):
    from welfare.models import StudentCategory
    student, _ = world
    StudentCategory.all_objects.create(organization=org_a, student=student, category='rte', is_rte=True, rte_reference_no='R-1')
    teacher = make_client(org_a, 'school_staff')                      # teaches no section in this school
    assert teacher.get('/welfare/student-categories/').json()['results'] == []
    assert len(make_client(org_a, 'school_admin').get('/welfare/student-categories/').json()['results']) == 1
