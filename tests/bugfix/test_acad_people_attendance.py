from datetime import date

from academics.models import (
    Attendance, AttendanceSession, AttendanceSettings, Course, Subject,
)
from .acad_people_helpers import *  # noqa


def results(r):
    return r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data


def mk_session(org, code='morning'):
    return AttendanceSession.all_objects.create(organization=org, name=code.title(), code=code)


def mk_att(org, student=None, d=date(2026, 1, 5), session=None):
    student = student or make_student(org)
    return Attendance.objects.create(student=student, section=student.current_section,
                                     academic_year=student.academic_year, date=d, status='present',
                                     session=session)


# ---- subjects / courses -------------------------------------------------

def test_duplicate_subject_code_same_school_is_400_other_school_ok(org_a, org_b, make_client):
    ca, cb = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    assert ca.post('/academics/subjects/', {'name': 'Math', 'code': 'MTH'}, format='json').status_code == 201
    assert ca.post('/academics/subjects/', {'name': 'Math2', 'code': 'MTH'}, format='json').status_code == 400
    assert cb.post('/academics/subjects/', {'name': 'Math', 'code': 'MTH'}, format='json').status_code == 201


def test_subject_update_keeps_own_code(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    s = make_subject(org_a, 'ENG')
    assert c.patch(f'/academics/subjects/{s.id}/', {'code': 'ENG', 'name': 'English'}, format='json').status_code == 200


def test_courses_are_school_scoped(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    secb = make_section(org_b)
    Course.objects.create(section=secb, subject=make_subject(org_b), academic_year=secb.academic_year)
    seca = make_section(org_a)
    mine = Course.objects.create(section=seca, subject=make_subject(org_a), academic_year=seca.academic_year)
    r = c.get('/academics/courses/')
    assert r.status_code == 200
    assert [x['id'] for x in results(r)] == [str(mine.id)]


def test_course_create_with_other_school_refs_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    secb = make_section(org_b)
    r = c.post('/academics/courses/', {'section': str(secb.id), 'subject': str(make_subject(org_b).id),
                                       'academic_year': str(secb.academic_year_id)}, format='json')
    assert r.status_code == 400
    seca = make_section(org_a)
    r = c.post('/academics/courses/', {'section': str(seca.id), 'subject': str(make_subject(org_a).id),
                                       'academic_year': str(seca.academic_year_id)}, format='json')
    assert r.status_code == 201, r.content


# ---- sessions / settings ------------------------------------------------

def test_session_code_unique_per_school(org_a, org_b, make_client):
    ca, cb = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    body = {'name': 'Morning', 'code': 'morning'}
    assert ca.post('/academics/attendance-sessions/', body, format='json').status_code == 201
    assert cb.post('/academics/attendance-sessions/', body, format='json').status_code == 201
    assert ca.post('/academics/attendance-sessions/', body, format='json').status_code == 400
    assert [x['code'] for x in results(ca.get('/academics/attendance-sessions/'))] == ['morning']
    assert AttendanceSession.all_objects.filter(organization=org_b).count() == 1


def test_session_cross_school_detail_404(org_a, org_b, make_client):
    other = mk_session(org_b)
    c = make_client(org_a, 'school_admin')
    assert c.get(f'/academics/attendance-sessions/{other.id}/').status_code == 404
    assert c.delete(f'/academics/attendance-sessions/{other.id}/').status_code == 404


def test_session_write_requires_admin(org_a, make_client):
    body = {'name': 'Morning', 'code': 'm'}
    assert make_client(org_a, 'school_staff').post('/academics/attendance-sessions/', body, format='json').status_code == 403
    for role in ('student', 'parent'):
        assert make_client(org_a, role).get('/academics/attendance-sessions/').status_code == 403


def test_attendance_settings_per_school(org_a, org_b, make_client):
    ca, cb = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    ra = ca.get('/academics/attendance-settings/')
    rb = cb.get('/academics/attendance-settings/')
    assert len(results(ra)) == 1 and len(results(rb)) == 1
    assert results(ra)[0]['id'] != results(rb)[0]['id']
    sid = results(ra)[0]['id']
    assert ca.patch(f'/academics/attendance-settings/{sid}/', {'low_attendance_threshold': '60'}, format='json').status_code == 200
    assert cb.patch(f'/academics/attendance-settings/{sid}/', {'low_attendance_threshold': '10'}, format='json').status_code == 404
    assert AttendanceSettings.all_objects.get(organization=org_b).low_attendance_threshold == 75
    # POST does not create a second row
    ca.post('/academics/attendance-settings/', {'low_attendance_threshold': '55'}, format='json')
    assert AttendanceSettings.all_objects.filter(organization=org_a).count() == 1
    assert AttendanceSettings.all_objects.get(organization=org_a).low_attendance_threshold == 55


def test_settings_threshold_used_per_school(org_a, org_b, make_client):
    ca = make_client(org_a, 'school_admin')
    AttendanceSettings.all_objects.create(organization=org_b, low_attendance_threshold=10)
    AttendanceSettings.all_objects.create(organization=org_a, low_attendance_threshold=90)
    st = make_student(org_a)
    r = ca.get(f'/academics/attendance/analytics/student/{st.id}/')
    assert r.status_code == 200 and r.data['threshold'] == 90.0


def test_attendance_settings_write_requires_admin(org_a, make_client):
    c = make_client(org_a, 'school_staff')
    assert c.get('/academics/attendance-settings/').status_code == 200
    assert c.post('/academics/attendance-settings/', {'low_attendance_threshold': '1'}, format='json').status_code == 403


# ---- attendance records -------------------------------------------------

def test_attendance_list_is_school_scoped(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    mine, theirs = mk_att(org_a), mk_att(org_b)
    ids = [x['id'] for x in results(c.get('/academics/attendance/'))]
    assert ids == [str(mine.id)]
    assert c.get(f'/academics/attendance/{theirs.id}/').status_code == 404
    assert c.delete(f'/academics/attendance/{theirs.id}/').status_code == 404
    for url in ('analytics/daily/?date=2026-01-05', 'analytics/export/'):
        r = c.get('/academics/attendance/' + url)
        assert r.status_code == 200


def test_attendance_create_cross_school_student_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    other = make_student(org_b)
    seca = make_section(org_a)
    r = c.post('/academics/attendance/', {'student': str(other.id), 'section': str(seca.id),
                                          'academic_year': str(seca.academic_year_id),
                                          'date': '2026-01-05', 'status': 'present'}, format='json')
    assert r.status_code == 400, r.content


def test_attendance_single_create_ok(org_a, make_client):
    c = make_client(org_a, 'school_staff')
    st = make_student(org_a)
    r = c.post('/academics/attendance/', {'student': str(st.id), 'section': str(st.current_section_id),
                                          'academic_year': str(st.academic_year_id),
                                          'date': date.today().isoformat(), 'status': 'present'}, format='json')
    assert r.status_code == 201, r.content


def test_attendance_write_roles(org_a, make_client):
    st = make_student(org_a)
    body = {'section_id': str(st.current_section_id), 'date': '2026-01-05',
            'attendance_records': [{'student_id': str(st.id), 'status': 'present'}]}
    for role in ('student', 'parent'):
        c = make_client(org_a, role)
        assert c.post('/academics/attendance/bulk-create/', body, format='json').status_code == 403
        if role == 'student':
            # a student may list ONLY their own attendance (here: none, no linked record)
            r = c.get('/academics/attendance/')
            assert r.status_code == 200 and r.data['results'] == []
        else:
            assert c.get('/academics/attendance/').status_code == 403


def test_bulk_create_ok_and_rejects_foreign_student(org_a, org_b, make_client):
    c = make_client(org_a, 'school_staff')
    sec = make_section(org_a)
    mine = make_student(org_a, sec)
    outsider = make_student(org_a)          # other section, same school
    foreign = make_student(org_b)
    # staff may back-date only max_backdated_days, so use today
    ok = {'section_id': str(sec.id), 'date': date.today().isoformat(),
          'attendance_records': [{'student_id': str(mine.id), 'status': 'present'}]}
    assert c.post('/academics/attendance/bulk-create/', ok, format='json').status_code == 201
    for bad in (outsider, foreign):
        body = dict(ok, attendance_records=[{'student_id': str(mine.id), 'status': 'absent'},
                                            {'student_id': str(bad.id), 'status': 'present'}])
        r = c.post('/academics/attendance/bulk-create/', body, format='json')
        assert r.status_code == 400
        assert not Attendance.objects.filter(student=bad).exists()
    assert Attendance.objects.get(student=mine).status == 'present'  # nothing half-written


def test_bulk_create_other_school_section_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_b)
    st = make_student(org_b, sec)
    body = {'section_id': str(sec.id), 'date': '2026-01-05',
            'attendance_records': [{'student_id': str(st.id), 'status': 'present'}]}
    assert c.post('/academics/attendance/bulk-create/', body, format='json').status_code == 400


def test_mark_all_present_other_school_section(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_b)
    make_student(org_b, sec)
    r = c.post('/academics/attendance/mark-all-present/', {'class_id': str(sec.id), 'date': '2026-01-05'}, format='json')
    assert r.status_code == 400
    assert Attendance.objects.count() == 0


def test_by_class_missing_params_and_unknown_class(org_a, org_b, make_client):
    c = make_client(org_a, 'school_staff')
    assert c.get('/academics/attendance/by-class/').status_code == 400
    assert c.get('/academics/attendance/by-class/?class_id=abc&date=2026-01-05').status_code == 404
    import uuid
    assert c.get(f'/academics/attendance/by-class/?class_id={uuid.uuid4()}&date=2026-01-05').status_code == 404
    other = make_section(org_b)
    assert c.get(f'/academics/attendance/by-class/?class_id={other.id}&date=2026-01-05').status_code == 404
    mine = make_section(org_a)
    make_student(org_a, mine)
    r = c.get(f'/academics/attendance/by-class/?class_id={mine.id}&date=2026-01-05')
    assert r.status_code == 200 and r.data['total_students'] == 1
