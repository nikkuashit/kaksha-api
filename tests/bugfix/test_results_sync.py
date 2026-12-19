"""Publishing an exam creates the per-student results that parents, students and trends read (nobody called the
calculate/publish endpoints, so those rows never existed)."""
from io import StringIO

import pytest
from django.core.management import call_command

from academics.models import ExamResult
from tests.bugfix.acad_helpers import make_exam, make_exam_type, make_grade, make_mark, make_section, make_student, make_subject, make_year

pytestmark = pytest.mark.django_db


@pytest.fixture
def klass(org_a):
    year = make_year(org_a, current=True)
    section = make_section(org_a, make_grade(org_a, year))
    etype = make_exam_type(org_a)
    kids = [make_student(org_a, section, roll=str(i)) for i in (1, 2, 3)]
    maths = make_exam(org_a, section=section, subject=make_subject(org_a), exam_type=etype, year=year)
    sci = make_exam(org_a, section=section, subject=make_subject(org_a), exam_type=etype, year=year)
    for kid, (m, s) in zip(kids[:2], [(90, 70), (40, 40)]):
        make_mark(maths, kid, m)
        make_mark(sci, kid, s)
    return {'section': section, 'etype': etype, 'kids': kids, 'maths': maths, 'sci': sci, 'year': year}


def test_nothing_exists_until_the_exam_is_published(org_a, klass):
    assert not ExamResult.objects.exists()


def test_publishing_one_exam_creates_ranked_published_results(org_a, make_client, klass):
    admin = make_client(org_a, 'school_admin')
    assert admin.post(f"/academics/exams/{klass['maths'].id}/publish/").status_code == 200
    rows = {r.student_id: r for r in ExamResult.objects.all()}
    a, b, c = (rows.get(k.id) for k in klass['kids'])
    assert a and b and c is None                          # the student with no marks gets no row
    assert a.is_published and a.published_at and a.percentage == 80 and a.grade == 'A' and a.rank == 1
    assert b.percentage == 40 and b.rank == 2


def test_publishing_again_does_not_duplicate_and_picks_up_changed_marks(org_a, make_client, klass):
    admin = make_client(org_a, 'school_admin')
    admin.post(f"/academics/exams/{klass['maths'].id}/publish/")
    from academics.models import StudentMark
    StudentMark.objects.filter(student=klass['kids'][1], exam=klass['maths']).update(marks_obtained=100)
    admin.post(f"/academics/exams/{klass['sci'].id}/publish/")
    assert ExamResult.objects.count() == 2
    second = ExamResult.objects.get(student=klass['kids'][1])
    assert second.percentage == 70 and second.rank in (1, 2)


def test_bulk_publish_for_a_section_creates_results_once_per_exam_type(org_a, make_client, klass):
    r = make_client(org_a, 'school_admin').post('/academics/exams/bulk_publish/', {'section_id': str(klass['section'].id)}, format='json')
    assert r.status_code == 200 and ExamResult.objects.count() == 2
    assert all(x.is_published for x in ExamResult.objects.all())


def test_the_student_trend_screen_now_has_data_after_publishing(org_a, make_client, klass):
    admin = make_client(org_a, 'school_admin')
    admin.post(f"/academics/exams/{klass['maths'].id}/publish/")
    body = admin.get(f"/academics/analytics/student/{klass['kids'][0].id}/").json()
    assert len(body['exam_wise_performance']) == 1 and body['exam_wise_performance'][0]['percentage'] == 80.0


def test_a_class_wide_exam_is_computed_for_every_section_of_the_class(org_a, make_client, klass):
    other = make_section(org_a, klass['section'].grade, name='B')
    kid = make_student(org_a, other, roll='9')
    wide = make_exam(org_a, section=None, grade=klass['section'].grade, subject=make_subject(org_a), exam_type=klass['etype'], year=klass['year'])
    make_mark(wide, kid, 60)
    make_mark(wide, klass['kids'][0], 50)
    make_client(org_a, 'school_admin').post(f'/academics/exams/{wide.id}/publish/')
    assert ExamResult.objects.filter(student=kid, section=other).exists()
    assert ExamResult.objects.filter(student=klass['kids'][0], section=klass['section']).exists()


def test_the_command_backfills_exams_published_before_this_existed(org_a, klass):
    from academics.models import Exam
    Exam.objects.filter(pk__in=[klass['maths'].pk, klass['sci'].pk]).update(is_published=True)
    assert not ExamResult.objects.exists()
    out = StringIO()
    call_command('sync_exam_results', stdout=out)
    assert ExamResult.objects.count() == 2 and 'result rows written' in out.getvalue()
    call_command('sync_exam_results', stdout=StringIO())
    assert ExamResult.objects.count() == 2


def test_other_schools_are_never_touched(org_a, org_b, make_client, klass):
    year_b = make_year(org_b, current=True)
    sec_b = make_section(org_b, make_grade(org_b, year_b))
    kid_b = make_student(org_b, sec_b)
    exam_b = make_exam(org_b, section=sec_b, subject=make_subject(org_b), year=year_b)
    make_mark(exam_b, kid_b, 70)
    make_client(org_a, 'school_admin').post(f"/academics/exams/{klass['maths'].id}/publish/")
    assert not ExamResult.objects.filter(student=kid_b).exists()
    assert make_client(org_a, 'school_admin').post(f'/academics/exams/{exam_b.id}/publish/').status_code == 404
