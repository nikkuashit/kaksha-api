"""E2E-pass fixes: admin dashboard payment author, report-card exam scope, cache key."""
from datetime import date
from decimal import Decimal

import pytest
from reportlab.platypus import Table

from academics.models import SchoolSettings
from reports.exam_scope import exams_for_section
from reports.models import ReportCard, ReportCardTemplate
from reports.pdf_generator import ReportCardPDFGenerator
from tests.bugfix.acad_helpers import make_exam, make_exam_type, make_mark, make_subject
from tests.bugfix.acad_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


# ---- 1. admin dashboard with a payment recorded by a user -------------------
def test_admin_dashboard_with_payment_created_by(org_a, make_client):
    from fees.models import FeePayment
    from tests.bugfix.money_helpers import make_fee
    admin = make_client(org_a, 'school_admin')
    fee = make_fee(org_a)
    FeePayment.objects.create(student_fee=fee, amount=Decimal('100'), payment_date=date.today(),
                              payment_method='cash', created_by=admin.profile)
    FeePayment.objects.create(student_fee=fee, amount=Decimal('50'), payment_date=date.today(),
                              payment_method='cash', created_by=None)
    r = admin.get('/reports/dashboard/admin_dashboard/')
    assert r.status_code == 200, r.content
    names = [a['user_name'] for a in r.json()['recent_activities'] if a['type'] == 'payment']
    assert admin.user.username in names and None in names


# ---- 2. exam scope + percentage ----------------------------------------------
@pytest.fixture
def scoped(org_a):
    year = make_year(org_a)
    grade = make_grade(org_a, year, 8)
    sec_a = make_section(org_a, grade, 'A')
    sec_b = make_section(org_a, grade, 'B')
    student = make_student(org_a, sec_a)
    et = make_exam_type(org_a)
    tpl = ReportCardTemplate.all_objects.create(organization=org_a, name='T', is_default=True, is_active=True)
    # section-scoped exams with NULL grade (as seeded in the demo school)
    mine = []
    for i, m in enumerate((64, 88, 80)):
        e = make_exam(org_a, section=sec_a, subject=make_subject(org_a), exam_type=et, year=year)
        e.grade = None
        e.save()
        make_mark(e, student, m)
        mine.append(e)
    # the other section's exams must not count
    other = make_exam(org_a, section=sec_b, subject=make_subject(org_a), exam_type=et, year=year)
    other.grade = None
    other.save()
    # grade-wide exam (no section) applies to both sections
    grade_wide = make_exam(org_a, grade=grade, subject=make_subject(org_a), exam_type=et, year=year)
    make_mark(grade_wide, student, 50)
    # a different grade's exam never applies
    foreign = make_exam(org_a, grade=make_grade(org_a, year, 9), subject=make_subject(org_a), exam_type=et, year=year)
    return dict(year=year, sec_a=sec_a, student=student, et=et, tpl=tpl, mine=mine,
                other=other, grade_wide=grade_wide, foreign=foreign)


def _card(org, s):
    rc = ReportCard.objects.create(student=s['student'], academic_year=s['year'], section=s['sec_a'],
                                   term='Term 1', template=s['tpl'])
    rc.exam_types.set([s['et']])
    return rc


def test_exam_scope_helper(scoped):
    ids = set(exams_for_section(scoped['year'], [scoped['et']], scoped['sec_a']).values_list('id', flat=True))
    assert ids == {e.id for e in scoped['mine']} | {scoped['grade_wide'].id}
    assert scoped['other'].id not in ids and scoped['foreign'].id not in ids


def _story_text(gen):
    out = []
    for fl in gen.build_story():
        if isinstance(fl, Table):
            for row in fl._cellvalues:
                for cell in row:
                    out.append(getattr(cell, 'text', None) or str(cell))
    return ' | '.join(out)


@pytest.mark.parametrize('board', ['generic', 'cbse', 'icse', 'state'])
@pytest.mark.parametrize('language', ['en', 'en_hi'])
def test_report_card_shows_section_scoped_marks(org_a, scoped, board, language):
    rc = _card(org_a, scoped)
    text = _story_text(ReportCardPDFGenerator(rc, scoped['tpl'], board, language))
    for e in scoped['mine']:
        assert e.subject.name in text
    assert scoped['other'].subject.name not in text
    assert '80' in text and '88' in text


def test_generate_percentage_uses_only_applicable_exams(org_a, make_client, scoped):
    admin = make_client(org_a, 'school_admin')
    payload = {'student_id': str(scoped['student'].id), 'academic_year_id': str(scoped['year'].id),
               'term': 'Term 1', 'exam_type_ids': [str(scoped['et'].id)]}
    r = admin.post('/reports/report-cards/generate/', payload, format='json')
    assert r.status_code == 201, r.content
    rc = ReportCard.objects.get(id=r.json()['report_cards'][0]['id'])
    # 64+88+80+50 = 282 of 4 applicable exams x 100 = 400 (other section / other grade excluded)
    assert rc.total_marks == Decimal('282.00') and rc.max_marks == Decimal('400.00')
    assert rc.percentage == Decimal('70.50')


# ---- 8. cached PDF follows board/language setting -----------------------------
def test_download_cache_follows_settings(org_a, make_client, scoped):
    admin = make_client(org_a, 'school_admin')
    rc = _card(org_a, scoped)
    r1 = admin.get(f'/reports/report-cards/{rc.id}/download/')
    assert r1.status_code == 200
    r1b = admin.get(f'/reports/report-cards/{rc.id}/download/')
    assert r1b.content == r1.content  # cached copy reused while unchanged
    ss = SchoolSettings.all_objects.filter(organization=org_a).first() or SchoolSettings.all_objects.create(organization=org_a)
    ss.report_card_board, ss.report_card_language = 'cbse', 'en_hi'
    ss.save()
    r2 = admin.get(f'/reports/report-cards/{rc.id}/download/')
    assert r2.status_code == 200 and r2.content != r1.content
    rc.refresh_from_db()
    assert rc.pdf_file.name.endswith('_cbse_en_hi.pdf')
