"""API bits added for the web bug-fix pass (additive fields the web client needs)."""
import pytest

from tests.bugfix.ops_a_helpers import make_employee

pytestmark = pytest.mark.django_db


def rows(r):
    d = r.json()
    return d['results'] if isinstance(d, dict) and 'results' in d else d


def test_employee_list_exposes_user_profile_id_for_subject_teacher_fk(org_a, make_client):
    """C2b: SubjectTeacher.teacher is a UserProfile id, not the EmployeeProfile id."""
    admin = make_client(org_a, 'school_admin')
    teacher = make_client(org_a, 'school_staff')
    emp = make_employee(org_a, user=teacher.user)
    data = {e['id']: e for e in rows(admin.get('/hr/employees/'))}
    assert data[str(emp.id)]['user_profile_id'] == str(teacher.profile.id)
    assert str(emp.id) != str(teacher.profile.id)


def test_employee_directory_exposes_user_profile_id_for_staff(org_a, make_client):
    teacher = make_client(org_a, 'school_staff')
    emp = make_employee(org_a, user=teacher.user)
    other = make_employee(org_a)  # a login without a UserProfile
    data = {e['id']: e for e in rows(teacher.get('/hr/employees/'))}
    assert data[str(emp.id)]['user_profile_id'] == str(teacher.profile.id)
    assert data[str(other.id)]['user_profile_id'] is None


# ------------------------------------------------------------------ H11: certificate list revoked state
def test_certificate_list_exposes_revoked_state(org_a, make_client):
    from tests.bugfix.test_money_certificates import issue, make_kid, make_template
    admin = make_client(org_a, 'school_admin')
    kid, tpl = make_kid(org_a), make_template(org_a)
    cert_id = issue(admin, kid, tpl).json()['id']
    rows_ = rows(admin.get('/certificates/certificates/'))
    row = next(r for r in rows_ if r['id'] == cert_id)
    assert row['is_valid'] is True and row['revoked_at'] is None and row['revocation_reason'] == ''
    assert admin.post(f'/certificates/certificates/{cert_id}/revoke/', {'reason': 'Issued in error'},
                      format='json').status_code == 200
    row = next(r for r in rows(admin.get('/certificates/certificates/')) if r['id'] == cert_id)
    assert row['is_valid'] is False
    assert row['revoked_at'] is not None
    assert row['revocation_reason'] == 'Issued in error'
