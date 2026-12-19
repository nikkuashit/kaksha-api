"""Exam Analytics dashboard: class results come from the submitted marks, with no ExamResult rows needed.

Nothing in the web app ever calculated or published ExamResult rows, so the dashboard read nothing and showed nothing.
"""
import pytest

from academics.models import ExamResult
from tests.bugfix.acad_helpers import make_exam, make_exam_type, make_grade, make_mark, make_section, make_student, make_subject, make_year

pytestmark = pytest.mark.django_db


def url(section):
    return f'/academics/analytics/class/{section.id}/'


@pytest.fixture
def klass(org_a):
    year = make_year(org_a, current=True)
    section = make_section(org_a, make_grade(org_a, year))
    t1, t2 = make_exam_type(org_a), make_exam_type(org_a)
    maths, sci = make_subject(org_a), make_subject(org_a)
    kids = [make_student(org_a, section, roll=str(i)) for i in (1, 2, 3, 4)]
    exams = {'t1m': make_exam(org_a, section=section, subject=maths, exam_type=t1, year=year),
             't1s': make_exam(org_a, section=section, subject=sci, exam_type=t1, year=year),
             't2m': make_exam(org_a, section=section, subject=maths, exam_type=t2, year=year)}
    # t1: ana 90+80, bo 50+50, cy 30+20, di nothing entered (4 students, 3 with marks)
    for kid, (m, s) in zip(kids[:3], [(90, 80), (50, 50), (30, 20)]):
        make_mark(exams['t1m'], kid, m)
        make_mark(exams['t1s'], kid, s)
    make_mark(exams['t2m'], kids[0], 60)
    return {'org': org_a, 'year': year, 'section': section, 't1': t1, 't2': t2, 'kids': kids, 'exams': exams}


def test_no_result_rows_exist_yet_but_the_dashboard_still_has_numbers(org_a, make_client, klass):
    assert not ExamResult.objects.exists()
    r = make_client(org_a, 'school_admin').get(url(klass['section']), {'exam_type_id': str(klass['t1'].id)})
    body = r.json()
    assert r.status_code == 200 and body['statistics']['total_students'] == 4
    assert body['statistics']['average_percentage'] == 53.33                    # (85 + 50 + 25) / 3
    assert body['statistics']['highest_percentage'] == 85 and body['statistics']['lowest_percentage'] == 25
    assert body['statistics']['pass_rate'] == 66.67                              # two of three are at 40% or more
    assert not ExamResult.objects.exists()                                        # reading the dashboard writes nothing


def test_grades_ranks_and_top_performers(org_a, make_client, klass):
    body = make_client(org_a, 'school_admin').get(url(klass['section']), {'exam_type_id': str(klass['t1'].id)}).json()
    assert body['grade_distribution'] == {'A': 1, 'C': 1, 'F': 1}
    top = body['top_performers']
    assert [t['student_id'] for t in top] == [str(k.id) for k in klass['kids'][:3]]
    assert [t['rank'] for t in top] == [1, 2, 3] and top[0]['percentage'] == 85.0 and top[0]['grade'] == 'A'


def test_all_exam_types_together_and_one_type_alone_differ_as_expected(org_a, make_client, klass):
    c = make_client(org_a, 'school_admin')
    both = c.get(url(klass['section'])).json()['statistics']
    only_t2 = c.get(url(klass['section']), {'exam_type_id': str(klass['t2'].id)}).json()['statistics']
    assert only_t2['total_students'] == 4 and only_t2['average_percentage'] == 60.0 and only_t2['pass_rate'] == 100.0
    assert both['average_percentage'] == 55.0                                    # (85 + 50 + 25 + 60) / 4 results


def test_absent_not_entered_and_draft_marks_do_not_count(org_a, make_client, klass):
    ana, bo, cy, di = klass['kids']
    make_mark(klass['exams']['t2m'], bo, 10, is_absent=True)
    make_mark(klass['exams']['t2m'], cy, 5, status='draft')
    make_mark(klass['exams']['t2m'], di, None)
    stats = make_client(org_a, 'school_admin').get(url(klass['section']), {'exam_type_id': str(klass['t2'].id)}).json()['statistics']
    assert stats['average_percentage'] == 60.0 and stats['total_students'] == 4


def test_an_unpublished_exam_is_included_and_shows_in_subject_wise(org_a, make_client, klass):
    assert not klass['exams']['t1m'].is_published
    body = make_client(org_a, 'school_admin').get(url(klass['section']), {'exam_type_id': str(klass['t1'].id)}).json()
    assert {s['code'] for s in body['subject_wise_performance']} == {klass['exams']['t1m'].subject.code, klass['exams']['t1s'].subject.code}
    assert body['subject_wise_performance'][0]['average'] >= body['subject_wise_performance'][-1]['average']


def test_ties_share_a_rank(org_a, make_client, klass):
    ana, bo, cy, di = klass['kids']
    make_mark(klass['exams']['t2m'], bo, 60)
    make_mark(klass['exams']['t2m'], cy, 30)
    top = make_client(org_a, 'school_admin').get(url(klass['section']), {'exam_type_id': str(klass['t2'].id)}).json()['top_performers']
    assert [t['rank'] for t in top] == [1, 1, 3]


def test_the_schools_own_grading_scale_is_used(org_a, make_client, klass):
    from academics.models import GradingSystem
    GradingSystem.all_objects.create(organization=org_a, name='Mine', grade_name='Gold', min_percentage=80, max_percentage=100,
                                     is_default=True, is_active=True)
    body = make_client(org_a, 'school_admin').get(url(klass['section']), {'exam_type_id': str(klass['t1'].id)}).json()
    assert body['top_performers'][0]['grade'] == 'Gold'


def test_a_class_with_no_marks_or_no_students_is_an_empty_answer_not_an_error(org_a, make_client):
    year = make_year(org_a, current=True)
    empty = make_section(org_a, make_grade(org_a, year))
    c = make_client(org_a, 'school_admin')
    assert c.get(url(empty)).status_code == 200
    make_student(org_a, empty)
    body = c.get(url(empty)).json()
    assert body['statistics']['average_percentage'] == 0 and body['top_performers'] == [] and body['grade_distribution'] == {}


def test_staff_may_look_parents_students_and_other_schools_may_not(org_a, org_b, make_client, klass):
    assert make_client(org_a, 'school_staff').get(url(klass['section'])).status_code == 200
    for role in ('parent', 'student'):
        assert make_client(org_a, role).get(url(klass['section'])).status_code == 403, role
    assert make_client(org_b, 'school_admin').get(url(klass['section'])).status_code == 404


def test_the_comparison_chart_gets_a_value_for_each_exam_type(org_a, make_client, klass):
    c = make_client(org_a, 'school_admin')
    t1 = c.get(url(klass['section']), {'exam_type_id': str(klass['t1'].id)}).json()['statistics']
    t2 = c.get(url(klass['section']), {'exam_type_id': str(klass['t2'].id)}).json()['statistics']
    assert t1['average_percentage'] != t2['average_percentage'] and t1['highest_percentage'] == 85 and t2['lowest_percentage'] == 60


def test_a_broken_grading_scale_leaves_grades_blank_instead_of_breaking_the_page(org_a, make_client, klass, monkeypatch):
    class Broken:
        def filter(self, *args, **kwargs):
            raise RuntimeError('scale unreadable')

    monkeypatch.setattr('academics.models.GradingSystem.all_objects', Broken())
    r = make_client(org_a, 'school_admin').get(url(klass['section']), {'exam_type_id': str(klass['t1'].id)})
    assert r.status_code == 200 and r.json()['top_performers'][0]['grade'] == ''
