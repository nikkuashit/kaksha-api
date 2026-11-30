"""Core bug fixes: accounts (roles, escalation, cross-school user management, signals, import)."""
import importlib
import io
import string

import pytest
from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from accounts.models import UserProfile
from accounts.utils import generate_password
from tests.bugfix.conftest import PASSWORD

User = get_user_model()


def _new_user(org, role='school_staff', **kw):
    n = User.objects.count()
    u = User.objects.create_user(f'u{n}-{role}', email=f'u{n}-{role}@x.com', password=PASSWORD, **kw)
    p = UserProfile(user=u, role=role, organization=org)
    p._skip_student_signal = p._skip_parent_signal = True
    p.save()
    return u, p


def _create_payload(role, **extra):
    return {'username': f'new-{role}', 'email': f'new-{role}@x.com', 'password': 'Sturdy#Pass-7391x',
            'role': role, **extra}


# ---- API-ACC-F15 / F16 / F17, RC2: roles and flags ----

def test_school_admin_cannot_create_super_admin(make_client, org_a):  # API-ACC-F15
    c = make_client(org_a, 'school_admin')
    r = c.post('/accounts/users/', _create_payload('super_admin'), format='json')
    assert r.status_code in (400, 403)
    assert not User.objects.filter(username='new-super_admin').exists()


def test_super_admin_can_create_super_admin_with_flags(make_client, org_a):
    c = make_client(org_a, 'super_admin')
    r = c.post('/accounts/users/', _create_payload('super_admin'), format='json')
    assert r.status_code == 201, r.content
    u = User.objects.get(username='new-super_admin')
    assert u.is_staff and u.is_superuser and u.profile.organization is None


@pytest.mark.parametrize('role', ['school_admin', 'school_staff', 'parent', 'student'])
def test_created_users_are_not_staff(make_client, org_a, role):  # API-ACC-F17 / RC2
    c = make_client(org_a, 'school_admin')
    r = c.post('/accounts/users/', _create_payload(role), format='json')
    assert r.status_code == 201, r.content
    u = User.objects.get(username=f'new-{role}')
    assert not u.is_staff and not u.is_superuser
    assert u.profile.organization == org_a


def test_super_admin_creates_school_user_in_resolved_school(make_client, org_a):
    c = make_client(org_a, 'super_admin')
    assert c.post('/accounts/users/', _create_payload('school_admin'), format='json').status_code == 201
    assert User.objects.get(username='new-school_admin').profile.organization == org_a


def test_school_admin_cannot_promote_same_school_user_to_super_admin(make_client, org_a):  # API-ACC-F16
    c = make_client(org_a, 'school_admin')
    u, _ = _new_user(org_a)
    r = c.patch(f'/accounts/users/{u.pk}/', {'role': 'super_admin'}, format='json')
    assert r.status_code in (400, 403)
    u.refresh_from_db()
    assert not u.is_superuser and u.profile.role == 'school_staff'
    # nor themselves
    r = c.patch(f'/accounts/users/{c.user.pk}/', {'role': 'super_admin'}, format='json')
    assert r.status_code in (400, 403)
    c.user.refresh_from_db()
    assert not c.user.is_superuser


def test_role_change_flips_flags_both_directions(make_client, org_a):
    sa = make_client(org_a, 'super_admin')
    u, _ = _new_user(org_a)
    assert sa.patch(f'/accounts/users/{u.pk}/', {'role': 'super_admin'}, format='json').status_code == 200
    u.refresh_from_db()
    assert u.is_staff and u.is_superuser
    r = sa.patch(f'/accounts/users/{u.pk}/', {'role': 'school_admin'}, format='json')
    assert r.status_code == 200
    u.refresh_from_db()
    assert not u.is_staff and not u.is_superuser
    assert u.profile.role == 'school_admin' and u.profile.organization == org_a


def test_school_admin_role_change_to_teacher_is_not_staff(make_client, org_a):
    c = make_client(org_a, 'school_admin')
    u, _ = _new_user(org_a, 'parent')
    assert c.patch(f'/accounts/users/{u.pk}/', {'role': 'school_staff'}, format='json').status_code == 200
    u.refresh_from_db()
    assert not u.is_staff


def test_migration_clears_staff_flags_for_non_super_admins(org_a):  # RC2 data migration
    mod = importlib.import_module('accounts.migrations.0006_clear_is_staff_for_non_super_admins')
    teacher, _ = _new_user(org_a, 'school_staff', is_staff=True)
    admin, _ = _new_user(org_a, 'school_admin', is_staff=True, is_superuser=True)
    sup, p = _new_user(None, 'super_admin', is_staff=True, is_superuser=True)
    noprofile = User.objects.create_user('np', password=PASSWORD, is_staff=True)
    mod.clear_flags(django_apps, None)
    for u in (teacher, admin, sup, noprofile):
        u.refresh_from_db()
    assert not teacher.is_staff and not admin.is_staff and not admin.is_superuser
    assert sup.is_staff and sup.is_superuser
    assert noprofile.is_staff  # no profile, untouched


# ---- API-ACC-F12 / F13 / F14: cross-school management ----

def test_cross_school_update_destroy_set_password_are_404(make_client, org_a, org_b):
    c = make_client(org_a, 'school_admin')
    victim, vp = _new_user(org_b)
    for ident in (victim.pk, vp.pk):
        assert c.patch(f'/accounts/users/{ident}/', {'first_name': 'X'}, format='json').status_code == 404
        assert c.get(f'/accounts/users/{ident}/').status_code == 404
        assert c.delete(f'/accounts/users/{ident}/').status_code == 404
        r = c.post(f'/accounts/users/{ident}/set_password/', {'password': 'Sturdy#Pass-7391x'}, format='json')
        assert r.status_code == 404
    victim.refresh_from_db()
    assert victim.is_active and victim.first_name != 'X' and victim.check_password(PASSWORD)


def test_same_school_management_still_works(make_client, org_a):
    c = make_client(org_a, 'school_admin')
    u, _ = _new_user(org_a)
    assert c.patch(f'/accounts/users/{u.pk}/', {'first_name': 'Neo'}, format='json').status_code == 200
    assert c.post(f'/accounts/users/{u.pk}/set_password/', {'password': 'Sturdy#Pass-7391x'}, format='json').status_code == 200
    assert c.delete(f'/accounts/users/{u.pk}/').status_code == 204
    u.refresh_from_db()
    assert u.first_name == 'Neo' and not u.is_active and u.check_password('Sturdy#Pass-7391x')


def test_update_by_profile_uuid_and_garbage_ids_do_not_500(make_client, org_a, org_b):
    c = make_client(org_a, 'school_admin')
    u, p = _new_user(org_a)
    assert c.patch(f'/accounts/users/{p.pk}/', {'first_name': 'Uu'}, format='json').status_code == 200
    for bad in ('not-a-uuid', '99999999', '12345678123456781234567812345678', '9' * 40):
        assert c.patch(f'/accounts/users/{bad}/', {'first_name': 'Q'}, format='json').status_code == 404, bad
        assert c.delete(f'/accounts/users/{bad}/').status_code == 404


def test_school_admin_without_school_sees_no_users(make_client, org_a):
    c = make_client(org_a, 'school_admin')
    _new_user(None, 'school_staff')  # a school-less user
    UserProfile.objects.filter(pk=c.profile.pk).update(organization=None)
    # blocked by the middleware, and the queryset itself is empty too
    from accounts.views import UserViewSet
    from rest_framework.test import APIRequestFactory
    view = UserViewSet()
    view.request = APIRequestFactory().get('/')
    view.request.user = User.objects.get(pk=c.user.pk)
    assert not view._scoped_profiles().exists()


# ---- login payload ----

def test_login_payload_has_organization(anon_client, make_client, org_a):
    c = make_client(org_a, 'school_staff')
    r = anon_client.post('/auth/login/', {'username': c.user.username, 'password': PASSWORD}, format='json')
    assert r.status_code == 200
    assert r.data['user']['organization'] == {'slug': org_a.slug, 'name': org_a.name}
    assert r.data['user']['role'] == 'school_staff'


def test_super_admin_login_organization_is_null(anon_client, make_client, org_a):
    c = make_client(org_a, 'super_admin')
    r = anon_client.post('/auth/login/', {'username': c.user.username, 'password': PASSWORD}, format='json')
    assert r.data['user']['organization'] is None and r.data['user']['role'] == 'super_admin'


@pytest.mark.django_db
def test_role_has_no_is_staff_fallback():
    from accounts.serializers import JWTUserDetailsSerializer
    staff = User.objects.create_user('st', password=PASSWORD, is_staff=True)
    sup = User.objects.create_superuser('su', 'su@x.com', PASSWORD)
    plain = User.objects.create_user('pl', password=PASSWORD)
    assert JWTUserDetailsSerializer(staff).data['role'] is None
    assert JWTUserDetailsSerializer(plain).data['role'] is None
    assert JWTUserDetailsSerializer(sup).data['role'] == 'super_admin'
    assert JWTUserDetailsSerializer(staff).data['organization'] is None


# ---- API-ACC-F26: signals copy organization ----

def test_student_signal_copies_organization(org_a):
    from academics.models import Student
    u = User.objects.create_user('stud1', password=PASSWORD, first_name='S', last_name='One')
    UserProfile.objects.create(user=u, role='student', organization=org_a)
    s = Student.all_objects.get(user_profile__user=u)
    assert s.organization_id == org_a.id


def test_parent_signal_copies_organization(org_a):
    from academics.models import Parent
    u = User.objects.create_user('par1', password=PASSWORD, first_name='P', last_name='One')
    UserProfile.objects.create(user=u, role='parent', organization=org_a)
    assert Parent.all_objects.get(user_profile__user=u).organization_id == org_a.id


def test_skip_flags_still_work(org_a):
    from academics.models import Student, Parent
    u1 = User.objects.create_user('skip1', password=PASSWORD)
    p = UserProfile(user=u1, role='student', organization=org_a)
    p._skip_student_signal = True
    p.save()
    u2 = User.objects.create_user('skip2', password=PASSWORD)
    p2 = UserProfile(user=u2, role='parent', organization=org_a)
    p2._skip_parent_signal = True
    p2.save()
    assert not Student.all_objects.filter(user_profile__user=u1).exists()
    assert not Parent.all_objects.filter(user_profile__user=u2).exists()


def test_admin_created_student_user_gets_creators_org(make_client, org_a):
    from academics.models import Student
    c = make_client(org_a, 'school_admin')
    r = c.post('/accounts/users/', _create_payload('student', admission_no='ADM-77'), format='json')
    assert r.status_code == 201, r.content
    assert Student.all_objects.get(user_profile__user__username='new-student').organization_id == org_a.id


# ---- API-ACC-F43 ----

def test_change_password_runs_validators(make_client, org_a):
    c = make_client(org_a, 'school_staff')
    r = c.post('/accounts/users/change-password/',
               {'current_password': PASSWORD, 'new_password': '12345678'}, format='json')
    assert r.status_code == 400 and 'new_password' in r.json()
    r = c.post('/accounts/users/change-password/',
               {'current_password': PASSWORD, 'new_password': 'password'}, format='json')
    assert r.status_code == 400
    r = c.post('/accounts/users/change-password/',
               {'current_password': PASSWORD, 'new_password': 'Sturdy#Pass-7391x'}, format='json')
    assert r.status_code == 200


def test_admin_set_password_runs_validators(make_client, org_a):
    c = make_client(org_a, 'school_admin')
    u, _ = _new_user(org_a)
    assert c.post(f'/accounts/users/{u.pk}/set_password/', {'password': '12345678'}, format='json').status_code == 400


# ---- API-ACC-U05 ----

def test_generate_password_never_ambiguous():
    bad = set('0Ol1Ii' + 'o')
    for _ in range(3000):
        pw = generate_password()
        assert not (set(pw) & bad), pw
        assert any(ch in string.ascii_uppercase for ch in pw)
        assert any(ch in string.ascii_lowercase for ch in pw)
        assert any(ch in string.digits for ch in pw)


# ---- API-ACC-F53 / F54 / F55: bulk import ----

def _xlsx(headers, rows, name='users.xlsx'):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append(['instructions'] * len(headers))
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile(name, buf.getvalue(),
                              content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def test_bulk_import_uppercase_extension_accepted(make_client, org_a):  # F53
    c = make_client(org_a, 'school_admin')
    f = _xlsx(['first_name', 'last_name', 'phone'], [['Ra', 'Sh', '9000000001']], name='PARENTS.XLSX')
    r = c.post('/accounts/users/bulk-import/', {'file': f, 'role': 'parent'}, format='multipart')
    assert r.status_code == 201, r.content
    u = User.objects.get(pk=r.json()['created_users'][0]['user_id'])
    assert not u.is_staff and u.profile.organization == org_a


def test_bulk_import_staff_not_is_staff(make_client, org_a):
    c = make_client(org_a, 'school_admin')
    f = _xlsx(['first_name', 'last_name', 'email', 'phone', 'employee_id'],
              [['T', 'Eacher', 't@x.com', '9000000002', 'E9']])
    r = c.post('/accounts/users/bulk-import/', {'file': f, 'role': 'school_staff'}, format='multipart')
    assert r.status_code == 201, r.content
    assert not User.objects.get(pk=r.json()['created_users'][0]['user_id']).is_staff


def test_bulk_import_corrupt_file_is_400(make_client, org_a):  # F54
    c = make_client(org_a, 'school_admin')
    f = SimpleUploadedFile('broken.xlsx', b'this is not a zip file at all')
    r = c.post('/accounts/users/bulk-import/', {'file': f, 'role': 'parent'}, format='multipart')
    assert r.status_code == 400


def test_bulk_import_numeric_header_is_not_500(make_client, org_a):  # F55
    c = make_client(org_a, 'school_admin')
    f = _xlsx(['first_name', 2024, 'last_name', 'phone'], [['Ra', 5, 'Sh', '9000000003']])
    r = c.post('/accounts/users/bulk-import/', {'file': f, 'role': 'parent'}, format='multipart')
    assert r.status_code in (201, 400)
    assert r.status_code != 500


def test_login_and_user_payload_student_id(anon_client, org_a):
    from academics.models import Student
    u = User.objects.create_user('stud-login', password=PASSWORD, first_name='S', last_name='L')
    UserProfile.objects.create(user=u, role='student', organization=org_a)  # signal creates the Student
    student = Student.all_objects.get(user_profile__user=u)
    r = anon_client.post('/auth/login/', {'username': 'stud-login', 'password': PASSWORD}, format='json')
    assert r.status_code == 200
    assert r.data['user']['student_id'] == str(student.pk)
    anon_client.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}", HTTP_X_ORG_SLUG=org_a.slug)
    assert anon_client.get('/auth/user/').json()['student_id'] == str(student.pk)


def test_student_id_is_null_without_student_row_or_other_roles(make_client, org_a):
    from accounts.serializers import JWTUserDetailsSerializer
    teacher = make_client(org_a, 'school_staff')
    assert JWTUserDetailsSerializer(teacher.user).data['student_id'] is None
    orphan = make_client(org_a, 'student')  # fixture skips the student signal: no Student row
    assert JWTUserDetailsSerializer(orphan.user).data['student_id'] is None
    nop = User.objects.create_user('nop-sid', password=PASSWORD)
    assert JWTUserDetailsSerializer(nop).data['student_id'] is None
