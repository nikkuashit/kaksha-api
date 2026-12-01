"""Admin password reset forces a password change; /accounts/users/me/ accepts an avatar upload."""
from django.core.files.uploadedfile import SimpleUploadedFile
import pytest

from accounts.models import UserProfile

NEW = 'Sturdy#Pass-7391x'
GIF = (b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,'
       b'\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;')


def test_admin_reset_sets_must_change_password(make_client, org_a):
    admin = make_client(org_a, 'school_admin')
    target = make_client(org_a, 'school_staff')
    assert not target.profile.must_change_password
    r = admin.post(f'/accounts/users/{target.user.pk}/set_password/', {'password': NEW}, format='json')
    assert r.status_code == 200
    assert r.data['must_change_password'] is True
    target.profile.refresh_from_db()
    assert target.profile.must_change_password is True
    assert target.user.__class__.objects.get(pk=target.user.pk).check_password(NEW)
    # middleware now blocks the user until the password is changed
    assert target.get('/academics/academic-years/').status_code == 403


def test_non_admin_cannot_reset_password(make_client, org_a):
    staff = make_client(org_a, 'school_staff')
    other = make_client(org_a, 'school_staff')
    assert staff.post(f'/accounts/users/{other.user.pk}/set_password/', {'password': NEW}, format='json').status_code == 403
    other.profile.refresh_from_db()
    assert not other.profile.must_change_password


def test_admin_cannot_reset_other_school_user(make_client, org_a, org_b):
    admin = make_client(org_a, 'school_admin')
    foreign = make_client(org_b, 'school_staff')
    assert admin.post(f'/accounts/users/{foreign.user.pk}/set_password/', {'password': NEW}, format='json').status_code == 404
    foreign.profile.refresh_from_db()
    assert not foreign.profile.must_change_password


def test_admin_setting_own_password_does_not_force_change(make_client, org_a):
    admin = make_client(org_a, 'school_admin')
    assert admin.post(f'/accounts/users/{admin.user.pk}/set_password/', {'password': NEW}, format='json').status_code == 200
    admin.profile.refresh_from_db()
    assert not admin.profile.must_change_password


def test_me_patch_accepts_avatar(make_client, org_a, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    staff = make_client(org_a, 'school_staff')
    f = SimpleUploadedFile('me.gif', GIF, content_type='image/gif')
    r = staff.patch('/accounts/users/me/', {'avatar': f}, format='multipart')
    assert r.status_code == 200, r.data
    assert r.data['avatar']
    assert UserProfile.objects.get(pk=staff.profile.pk).avatar
