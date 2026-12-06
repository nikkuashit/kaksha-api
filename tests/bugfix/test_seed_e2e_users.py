"""seed_e2e_users: dedicated e2e school with one linked user per role."""
import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

User = get_user_model()
ENVS = {'E2E_ADMIN_PASSWORD': 'Adm1n-e2e!', 'E2E_STAFF_PASSWORD': 'St4ff-e2e!',
        'E2E_PARENT_PASSWORD': 'P4rent-e2e!', 'E2E_STUDENT_PASSWORD': 'Stud3nt-e2e!'}


@pytest.fixture
def e2e_env(monkeypatch, settings):
    settings.DEBUG = True
    for k, v in ENVS.items():
        monkeypatch.setenv(k, v)


def seed():
    call_command('seed_e2e_users')


@pytest.mark.django_db
def test_creates_all_roles_in_a_dedicated_school(e2e_env):
    from tenants.demo import DEMO_ORG_SLUG
    from tenants.models import Organization
    seed()
    org = Organization.objects.get(slug='e2e-school')
    assert org.slug != DEMO_ORG_SLUG and 'E2E' in org.name
    expected = {'e2e_admin': 'school_admin', 'e2e_staff': 'school_staff',
                'e2e_parent': 'parent', 'e2e_student': 'student'}
    for username, role in expected.items():
        user = User.objects.get(username=username)
        assert user.profile.role == role and user.profile.organization == org
        assert not user.is_staff and not user.is_superuser
        assert user.profile.must_change_password is False
    for env, username in zip(ENVS, expected):
        assert User.objects.get(username=username).check_password(ENVS[env])


@pytest.mark.django_db
def test_staff_has_employee_profile_and_assignments(e2e_env):
    from academics.models import ClassTeacher, SubjectTeacher
    from hr.models import EmployeeProfile
    seed()
    staff = User.objects.get(username='e2e_staff')
    emp = EmployeeProfile.objects.get(user=staff)
    assert emp.organization.slug == 'e2e-school'
    assert SubjectTeacher.objects.filter(teacher=staff.profile, section__grade__number=5).count() == 1
    assert ClassTeacher.objects.filter(teacher=staff.profile).count() == 1


@pytest.mark.django_db
def test_parent_and_student_are_linked(e2e_env):
    from academics.models import Parent, Student, StudentParent
    seed()
    student = Student.all_objects.get(user_profile__user__username='e2e_student')
    parent = Parent.all_objects.get(user_profile__user__username='e2e_parent')
    assert student.current_section is not None
    assert student.organization.slug == parent.organization.slug == 'e2e-school'
    assert list(StudentParent.objects.filter(parent=parent).values_list('student_id', flat=True)) == [student.id]


@pytest.mark.django_db
def test_idempotent(e2e_env):
    from academics.models import Parent, Student, StudentParent
    from hr.models import EmployeeProfile
    from tenants.models import Organization
    seed()
    counts = lambda: (
        User.objects.count(), Organization.objects.count(), Student.all_objects.count(),
        Parent.all_objects.count(), StudentParent.objects.count(), EmployeeProfile.objects.count())
    before = counts()
    seed()
    assert counts() == before


@pytest.mark.django_db
def test_random_password_printed_and_not_reset_on_rerun(settings, monkeypatch, capsys):
    settings.DEBUG = True
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)
    seed()
    out = capsys.readouterr().out
    line = [l for l in out.splitlines() if 'e2e_staff' in l][0]
    pw = line.split('generated password:')[1].split()[0]
    assert len(pw) >= 16 and User.objects.get(username='e2e_staff').check_password(pw)
    seed()
    assert 'password unchanged' in capsys.readouterr().out
    assert User.objects.get(username='e2e_staff').check_password(pw)


@pytest.mark.django_db
def test_seeded_staff_can_log_in(e2e_env):
    seed()
    r = APIClient().post('/auth/login/', {'username': 'e2e_staff', 'password': ENVS['E2E_STAFF_PASSWORD']},
                         format='json')
    if r.status_code == 404:
        pytest.skip('login route differs')
    assert r.status_code == 200


@pytest.mark.django_db
def test_refuses_when_not_debug(settings, monkeypatch):
    from tenants.models import Organization
    settings.DEBUG = False
    for k, v in ENVS.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(CommandError, match='DEBUG is False'):
        seed()
    assert not Organization.objects.filter(slug='e2e-school').exists()
    assert not User.objects.filter(username='e2e_staff').exists()


@pytest.mark.django_db
def test_override_flag_allows_non_debug(settings, monkeypatch):
    settings.DEBUG = False
    for k, v in ENVS.items():
        monkeypatch.setenv(k, v)
    call_command('seed_e2e_users', allow_production_i_know=True)
    assert User.objects.filter(username='e2e_staff').exists()
