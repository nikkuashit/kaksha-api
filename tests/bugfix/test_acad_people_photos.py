import io

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from academics.models import StudentPhoto
from .acad_people_helpers import *  # noqa

URL = '/academics/student-photos/'


def results(r):
    return r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data


def png():
    buf = io.BytesIO()
    Image.new('RGB', (10, 10), 'red').save(buf, 'PNG')
    return SimpleUploadedFile('p.png', buf.getvalue(), content_type='image/png')


def mk_photo(student, status='pending'):
    return StudentPhoto.objects.create(student=student, academic_year=student.academic_year,
                                       image=png(), status=status)


def test_photo_list_school_scoped_and_detail_404(org_a, org_b, make_client, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    c = make_client(org_a, 'school_admin')
    mine, theirs = mk_photo(make_student(org_a)), mk_photo(make_student(org_b))
    assert [x['id'] for x in results(c.get(URL))] == [str(mine.id)]
    assert c.get(f'{URL}{theirs.id}/').status_code == 404
    assert c.post(f'{URL}{theirs.id}/approve/').status_code == 404
    assert c.delete(f'{URL}{theirs.id}/').status_code == 404
    r = c.get(URL + 'pending-approval/')
    assert r.data['count'] == 1


def test_expire_old_does_not_touch_other_school(org_a, org_b, make_client, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    c = make_client(org_a, 'school_admin')
    mine, theirs = mk_photo(make_student(org_a), 'approved'), mk_photo(make_student(org_b), 'approved')
    r = c.post(URL + 'expire-old/', {}, format='json')
    assert r.status_code == 200
    mine.refresh_from_db(); theirs.refresh_from_db()
    assert mine.status == 'expired' and theirs.status == 'approved'


def test_upload_for_other_school_student_rejected(org_a, org_b, make_client, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    c = make_client(org_a, 'school_admin')
    other = make_student(org_b)
    r = c.post(URL, {'student': str(other.id), 'academic_year': str(other.academic_year_id), 'image': png()},
               format='multipart')
    assert r.status_code == 400
    assert c.post(f'/academics/students/{other.id}/upload-photo/', {'image': png()}, format='multipart').status_code == 404
    mine = make_student(org_a)
    r = c.post(URL, {'student': str(mine.id), 'academic_year': str(mine.academic_year_id), 'image': png()},
               format='multipart')
    assert r.status_code == 201, r.content


def test_photo_roles(org_a, make_client, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    st = make_student(org_a)
    p = mk_photo(st)
    for role in ('student', 'parent', 'school_staff'):
        assert make_client(org_a, role).post(f'{URL}{p.id}/approve/').status_code == 403
    for role in ('student', 'parent'):
        c = make_client(org_a, role)
        assert c.post(URL, {'student': str(st.id), 'academic_year': str(st.academic_year_id), 'image': png()},
                      format='multipart').status_code == 403
    assert make_client(org_a, 'school_admin').post(f'{URL}{p.id}/approve/').status_code == 200


def test_student_sees_only_own_photos(org_a, make_client, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    s1, s2 = make_student(org_a), make_student(org_a)
    mine = mk_photo(s1); mk_photo(s2)
    c = make_client(org_a, 'student')
    s1.user_profile = c.profile; s1.save()
    assert [x['id'] for x in results(c.get(URL))] == [str(mine.id)]
