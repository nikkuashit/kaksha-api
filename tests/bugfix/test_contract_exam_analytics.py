"""At-risk students analytics (web contract drift fix): role checks and tenant isolation."""
from tests.bugfix.acad_helpers import (
    make_exam, make_exam_type, make_grade, make_mark, make_section, make_student, make_subject, make_year,
)

URL = '/academics/analytics/at-risk-students/'


def _class(org):
    year = make_year(org, current=True)
    section = make_section(org, make_grade(org, year))
    return section, make_student(org, section, roll='1'), make_student(org, section, roll='2'), make_student(org, section, roll='3')


def test_at_risk_lists_low_scorers(org_a, make_client):
    section, weak, mid, strong = _class(org_a)
    exam = make_exam(org_a, section)
    make_mark(exam, weak, 20)
    make_mark(exam, mid, 35)
    make_mark(exam, strong, 90)
    r = make_client(org_a, 'school_staff').get(URL, {'class_id': str(section.id), 'threshold': 40})
    assert r.status_code == 200, r.data
    by_id = {s['student_id']: s for s in r.data['students']}
    assert set(by_id) == {str(weak.id), str(mid.id)}
    assert by_id[str(weak.id)]['status'] == 'critical'
    assert by_id[str(mid.id)]['status'] == 'warning'
    assert r.data['students'][0]['student_id'] == str(weak.id)


def test_at_risk_requires_class_id(org_a, make_client):
    assert make_client(org_a, 'school_admin').get(URL).status_code == 400


def test_at_risk_forbidden_for_parent_and_student(org_a, make_client):
    section, *_ = _class(org_a)
    for role in ('parent', 'student'):
        assert make_client(org_a, role).get(URL, {'class_id': str(section.id)}).status_code == 403


def test_at_risk_other_school_section_is_404(org_a, org_b, make_client):
    section_b, *_ = _class(org_b)
    r = make_client(org_a, 'school_admin').get(URL, {'class_id': str(section_b.id)})
    assert r.status_code == 404
