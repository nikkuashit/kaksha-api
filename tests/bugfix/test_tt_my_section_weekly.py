"""timetable/entries/my_section_weekly/: a student's own section, or a parent's linked child."""
from datetime import time

from timetable.models import Period, TimetableEntry, TimetableTemplate
from .acad_people_helpers import *  # noqa

URL = '/timetable/entries/my_section_weekly/'


def _setup(org, section, subject_name_tag='x'):
    template = TimetableTemplate.objects.create(name='T', academic_year=section.academic_year, is_default=True)
    period = Period.all_objects.create(organization=org, name='P1', start_time=time(8), end_time=time(9),
                                       display_order=1)
    template.periods.add(period)
    TimetableEntry.objects.create(template=template, section=section, subject=make_subject(org),
                                  period=period, day_of_week=0, room='7')
    return template


def _student_client(org, make_client, student):
    c = make_client(org, 'student')
    student.user_profile = c.profile
    student.save()
    return c


def test_student_sees_own_section(org_a, make_client):
    stu = make_student(org_a)
    _setup(org_a, stu.current_section)
    other = make_section(org_a)
    _setup(org_a, other)
    r = _student_client(org_a, make_client, stu).get(URL)
    assert r.status_code == 200, r.content
    assert r.data['section_id'] == str(stu.current_section_id)
    assert len(r.data['days']) == 1 and len(r.data['periods']) == 1


def test_student_cannot_pick_other_section(org_a, make_client):
    stu = make_student(org_a)
    _setup(org_a, stu.current_section)
    other = make_section(org_a)
    _setup(org_a, other)
    r = _student_client(org_a, make_client, stu).get(URL, {'section': str(other.id), 'student': 'x'})
    assert r.data['section_id'] == str(stu.current_section_id)


def test_student_other_school_header_denied(org_a, org_b, make_client):
    stu = make_student(org_a)
    _setup(org_a, stu.current_section)
    c = make_client(org_a, 'student', header_org=org_b)
    c.profile.refresh_from_db()
    assert c.get(URL).status_code in (403, 404)


def test_student_without_record_404(org_a, make_client):
    assert make_client(org_a, 'student').get(URL).status_code == 404


def test_parent_only_linked_child(org_a, make_client):
    pc = make_client(org_a, 'parent')
    mine = make_parent(org_a, profile=pc.profile)
    s1, s2 = make_student(org_a), make_student(org_a)
    link(s1, mine)
    link(s2, make_parent(org_a))
    _setup(org_a, s1.current_section)
    _setup(org_a, s2.current_section)
    ok = pc.get(URL, {'student': str(s1.id)})
    assert ok.status_code == 200, ok.content
    assert ok.data['section_id'] == str(s1.current_section_id)
    assert pc.get(URL, {'student': str(s2.id)}).status_code == 404
    assert pc.get(URL).status_code == 400
    assert pc.get(URL, {'student': 'not-a-uuid'}).status_code == 404


def test_parent_cannot_reach_other_school_student(org_a, org_b, make_client):
    pc = make_client(org_a, 'parent')
    make_parent(org_a, profile=pc.profile)
    sb = make_student(org_b)
    _setup(org_b, sb.current_section)
    assert pc.get(URL, {'student': str(sb.id)}).status_code == 404


def test_staff_and_admin_forbidden(org_a, make_client):
    for role in ('school_admin', 'school_staff'):
        assert make_client(org_a, role).get(URL).status_code == 403
