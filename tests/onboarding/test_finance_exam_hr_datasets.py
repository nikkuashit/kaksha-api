"""exam_types_grading, fee_heads, fee_structures, leave_types_policies: domain rules, idempotence, workbook flow, tenancy."""
from decimal import Decimal

import pytest

from academics.models import ExamType, GradeRange, GradingScale, SchoolSettings
from fees.models import FeeStructure, FeeType
from fees.models_heads import FeeHead, ReceiptTemplate
from hr.models import Designation, LeavePolicy, LeaveType
from onboarding import registry, templates
from .helpers import BASE, YEAR_COLS, CLASS_COLS, commit_all, upload


def sheet(key, rows):
    """-> {sheet title: (header, rows)} from dicts keyed by column name."""
    ds = registry.get(key)
    header = [templates.header_text(c) for c in ds.columns]
    return {ds.sheet_name: (header, [[r.get(c.name, '') for c in ds.columns] for r in rows])}


def merge(*parts):
    out = {}
    for p in parts:
        out.update(p)
    return out


@pytest.fixture
def admin(org_a, make_client):
    return make_client(org_a, 'school_admin')


def issues(resp):
    return {(i['sheet'], i['row']): i for i in resp.data['issues']}


YEAR = {'Academic Years': (YEAR_COLS, [['2025-26', '2025-04-01', '2026-03-31', 'Yes', 'active']])}
CLASSES = {'Classes and Sections': (CLASS_COLS, [['2025-26', 'Class 5', '', 'A', '', '', ''],
                                                 ['2025-26', 'Class 6', '', 'A', '', '', '']])}


# ===================================================================== exam_types_grading
def bands(*spec, scale='CBSE 10', **extra):
    return [{'kind': 'grading_scale', 'name': scale, 'grade': g, 'min_percentage': lo, 'max_percentage': hi, **extra}
            for g, lo, hi in spec]


GOOD_BANDS = bands(('A', '80', '100'), ('B', '60', '79.99'), ('C', '33', '59.99'), ('D', '0', '32.99'))


def test_exam_types_create_update_unchanged(admin, org_a):
    rows = [{'kind': 'exam_type', 'name': 'Half Yearly', 'code': 'HY', 'max_marks': '80', 'weightage': '2',
             'display_order': '2', 'is_active': 'Yes'}] + GOOD_BANDS[:1] + [
        {'kind': 'setting', 'name': 'report_card_board', 'value': 'CBSE'}]
    r = upload(admin, sheet('exam_types_grading', rows))
    assert r.data['totals']['errors'] == 0 and r.data['totals']['create'] == 3
    commit_all(admin, r.data['id'])
    et = ExamType.all_objects.get(organization=org_a, code='HY')
    assert (et.default_max_marks, et.weightage, et.display_order) == (Decimal('80'), Decimal('2'), 2)
    assert SchoolSettings.all_objects.get(organization=org_a).report_card_board == 'cbse'
    # same file again: all unchanged
    r2 = upload(admin, sheet('exam_types_grading', rows))
    assert r2.data['totals']['unchanged'] == 3
    # update one value
    rows[0]['max_marks'] = '100'
    r3 = upload(admin, sheet('exam_types_grading', rows))
    assert r3.data['totals']['update'] == 1
    commit_all(admin, r3.data['id'])
    assert ExamType.all_objects.get(organization=org_a, code='HY').default_max_marks == Decimal('100')
    assert ExamType.all_objects.filter(organization=org_a).count() == 1


def test_exam_code_derived_and_blank_keeps(admin, org_a):
    r = upload(admin, sheet('exam_types_grading', [{'kind': 'exam_type', 'name': 'Unit Test 1', 'weightage': '3'}]))
    commit_all(admin, r.data['id'])
    et = ExamType.all_objects.get(organization=org_a)
    assert et.code == 'UNITTEST1' and et.default_max_marks == Decimal('100')
    r2 = upload(admin, sheet('exam_types_grading', [{'kind': 'exam_type', 'name': 'Unit Test 1'}]))
    assert r2.data['totals']['unchanged'] == 1


def test_grading_scale_commit_default_and_rerun(admin, org_a):
    rows = bands(('A', '80', '100'), ('B', '0', '79.99'), is_default='Yes', grade_point='4')
    commit_all(admin, upload(admin, sheet('exam_types_grading', rows)).data['id'])
    scale = GradingScale.all_objects.get(organization=org_a)
    assert scale.is_default and scale.ranges.count() == 2
    assert upload(admin, sheet('exam_types_grading', rows)).data['totals']['unchanged'] == 2
    rows[0]['max_percentage'] = '99'
    r = upload(admin, sheet('exam_types_grading', rows))
    assert r.data['totals']['update'] == 1
    commit_all(admin, r.data['id'])
    assert GradeRange.objects.get(grading_scale=scale, grade='A').max_percentage == Decimal('99.00')
    assert GradeRange.objects.filter(grading_scale=scale).count() == 2    # nothing deleted


def test_overlapping_bands_rejected_and_bad_rows_dont_block(admin, org_a):
    rows = bands(('A', '80', '100'), ('B', '70', '85'), ('C', '0', '79.99'), ('X', '60', '50'))
    r = upload(admin, sheet('exam_types_grading', rows))
    errs = issues(r)
    assert 'Overlaps grade A' in errs[('exam_types_grading', 3)]['errors'][0]['message']
    assert 'cannot be higher' in errs[('exam_types_grading', 5)]['errors'][0]['message']
    assert ('exam_types_grading', 2) not in errs
    commit_all(admin, r.data['id'], valid_only=True)
    assert set(GradeRange.objects.values_list('grade', flat=True)) == {'A', 'C'}


def test_band_overlap_with_saved_band_and_coverage_warning(admin, org_a):
    commit_all(admin, upload(admin, sheet('exam_types_grading', bands(('A', '90', '100')))).data['id'])
    r = upload(admin, sheet('exam_types_grading', bands(('B', '80', '95'))))
    assert 'Overlaps grade A' in issues(r)[('exam_types_grading', 2)]['errors'][0]['message']
    # replacing A in the same file is fine; the gap below 40 is warned about once
    r = upload(admin, sheet('exam_types_grading', bands(('A', '90', '100'), ('B', '40', '89'))))
    assert r.data['totals']['errors'] == 0
    warn = issues(r)[('exam_types_grading', 3)]['warnings'][0]['message']
    assert 'nothing covers 0-40' in warn


def test_touching_boundary_warns_only(admin):
    r = upload(admin, sheet('exam_types_grading', bands(('A', '90', '100'), ('B', '0', '90'))))
    assert r.data['totals']['errors'] == 0
    assert 'boundary' in issues(r)[('exam_types_grading', 3)]['warnings'][0]['message']


def test_setting_validation(admin):
    rows = [{'kind': 'setting', 'name': 'pass_percentage', 'value': '33'},
            {'kind': 'setting', 'name': 'report_card_board', 'value': 'nope'},
            {'kind': 'setting', 'name': 'report_card_language', 'value': 'English + Hindi'}]
    r = upload(admin, sheet('exam_types_grading', rows))
    errs = issues(r)
    assert 'Unknown setting' in errs[('exam_types_grading', 2)]['errors'][0]['message']
    assert 'Choose one of' in errs[('exam_types_grading', 3)]['errors'][0]['message']
    assert ('exam_types_grading', 4) not in errs


def test_exam_types_tenant_isolation(admin, org_b, make_client):
    ExamType.all_objects.create(organization=org_b, name='Annual', code='AN')
    r = upload(admin, sheet('exam_types_grading', [{'kind': 'exam_type', 'name': 'Annual', 'code': 'AN'}]))
    assert r.data['totals']['create'] == 1
    commit_all(admin, r.data['id'])
    assert ExamType.all_objects.filter(code='AN').count() == 2
    assert ExamType.all_objects.get(organization=org_b, code='AN').default_max_marks == Decimal('100.00')


# ===================================================================== fee_heads
def test_fee_heads_and_receipt_template(admin, org_a):
    rows = [{'code': 'tui', 'name': 'Tuition', 'kind': 'tuition', 'gst_percent': '0', 'receipt_series': 'tf'},
            {'code': 'BUS', 'name': 'Bus', 'kind': 'transport', 'gst_percent': '18', 'is_refundable': 'No'},
            {'row_type': 'receipt_template', 'numbering_prefix': 'sch', 'header_text': 'Korba', 'terms': 'No refund',
             'signatory_name': 'A. Rao', 'signatory_title': 'Accountant', 'show_head_breakdown': 'No'}]
    r = upload(admin, sheet('fee_heads', rows))
    assert r.data['totals']['errors'] == 0
    commit_all(admin, r.data['id'])
    assert FeeHead.all_objects.get(organization=org_a, code='TUI').receipt_series == 'TF'
    assert FeeHead.all_objects.get(organization=org_a, code='BUS').gst_percent == Decimal('18.00')
    tpl = ReceiptTemplate.all_objects.get(organization=org_a)
    assert (tpl.numbering_prefix, tpl.signatory_name, tpl.show_head_breakdown) == ('SCH', 'A. Rao', False)
    assert upload(admin, sheet('fee_heads', rows)).data['totals']['unchanged'] == 3
    rows[1]['gst_percent'] = '5'
    r = upload(admin, sheet('fee_heads', rows))
    assert r.data['totals']['update'] == 1
    commit_all(admin, r.data['id'])
    assert FeeHead.all_objects.filter(organization=org_a).count() == 2


def test_fee_head_validation_and_single_template(admin):
    rows = [{'code': '', 'name': 'X'}, {'code': 'NEW'}, {'code': 'ZZ', 'name': 'Z', 'receipt_series': 'a-b'},
            {'code': 'OK', 'name': 'Ok', 'gst_percent': '120'},
            {'row_type': 'receipt_template', 'header_text': 'a'}, {'row_type': 'receipt_template', 'footer_text': 'b'}]
    errs = issues(upload(admin, sheet('fee_heads', rows)))
    assert {k[1] for k in errs} == {2, 3, 4, 5, 7}
    assert 'Duplicate of row 6' in errs[('fee_heads', 7)]['errors'][0]['message']


def test_fee_heads_tenant_isolation(admin, org_a, org_b):
    FeeHead.all_objects.create(organization=org_b, name='Tuition', code='TUI')
    r = upload(admin, sheet('fee_heads', [{'code': 'TUI', 'name': 'Tuition'}]))
    assert r.data['totals']['create'] == 1
    commit_all(admin, r.data['id'])
    assert FeeHead.all_objects.filter(code='TUI').count() == 2


# ===================================================================== fee_structures
def fs(**kw):
    return {'academic_year': '2025-26', 'grade': 'Class 5', 'fee_head': 'TUI', 'amount': '12000', **kw}


def heads_sheet():
    return sheet('fee_heads', [{'code': 'TUI', 'name': 'Tuition', 'kind': 'tuition'}])


def test_fee_structures_cross_sheet_in_one_workbook(admin, org_a):
    sheets = merge(YEAR, CLASSES, heads_sheet(), sheet('fee_structures', [
        fs(fee_name='Tuition Fee', frequency='monthly', due_day='5', late_fee_type='daily_fixed', late_fee_value='10',
           max_late_fee='500'),
        fs(grade='Class 6', fee_name='Tuition Fee', amount='13000')]))
    r = upload(admin, sheets)
    assert r.data['totals']['errors'] == 0, r.data['issues']
    assert r.data['order'].index('fee_heads') < r.data['order'].index('fee_structures')
    commit_all(admin, r.data['id'])
    s = FeeStructure.objects.get(grade__name='Class 5')
    assert (s.amount, s.frequency, s.due_day, s.late_fee_per_day, s.max_late_fee) == (
        Decimal('12000'), 'monthly', 5, Decimal('10'), Decimal('500'))
    assert s.fee_head.code == 'TUI' and s.fee_type.name == 'Tuition Fee'
    assert FeeStructure.objects.count() == 2 and FeeType.all_objects.count() == 1
    from fees.models import StudentFee
    assert not StudentFee.objects.exists()
    r2 = upload(admin, sheets)
    assert r2.data['totals']['unchanged'] == r2.data['totals']['total']


def test_fee_structure_update_blank_keeps(admin, org_a):
    sheets = merge(YEAR, CLASSES, heads_sheet(), sheet('fee_structures', [fs(frequency='quarterly', due_day='7')]))
    commit_all(admin, upload(admin, sheets).data['id'])
    r = upload(admin, sheet('fee_structures', [fs(amount='15000')]))
    assert r.data['totals']['update'] == 1
    commit_all(admin, r.data['id'])
    s = FeeStructure.objects.get()
    assert s.amount == Decimal('15000') and s.frequency == 'quarterly' and s.due_day == 7
    assert s.fee_type.name == 'Tuition'      # name taken from the head


def test_fee_structure_unresolved_references_are_errors(admin):
    sheets = merge(YEAR, CLASSES, heads_sheet(), sheet('fee_structures', [
        fs(grade='Class 9'), fs(fee_head='GHOST', grade='Class 5'), fs(academic_year='1999-00'),
        fs(fee_head='', fee_name=''), fs(late_fee_type='percentage_per_month', late_fee_value='150', fee_name='B'),
        fs(late_fee_type='daily_fixed', fee_name='C')]))
    errs = issues(upload(admin, sheets))
    assert 'Class "Class 9" was not found' in errs[('fee_structures', 2)]['errors'][0]['message']
    assert 'Fee head "GHOST"' in errs[('fee_structures', 3)]['errors'][0]['message'] or \
        any('GHOST' in e['message'] for e in errs[('fee_structures', 3)]['errors'])
    assert 'Academic year' in errs[('fee_structures', 4)]['errors'][0]['message']
    assert 'Fee name' in errs[('fee_structures', 5)]['errors'][0]['message'] or \
        any('Fee name' in e['message'] for e in errs[('fee_structures', 5)]['errors'])
    assert 'cannot exceed 100' in errs[('fee_structures', 6)]['errors'][0]['message']
    assert 'greater than 0' in errs[('fee_structures', 7)]['errors'][0]['message']


def test_fee_structure_resolves_from_database_and_dupes(admin, org_a):
    commit_all(admin, upload(admin, merge(YEAR, CLASSES, heads_sheet())).data['id'])
    r = upload(admin, sheet('fee_structures', [fs(), fs(amount='1')]))
    assert r.data['totals']['create'] == 1
    assert 'Duplicate of row 2' in issues(r)[('fee_structures', 3)]['errors'][0]['message']
    commit_all(admin, r.data['id'], valid_only=True)
    assert FeeStructure.objects.get().amount == Decimal('12000')


def test_fee_structures_tenant_isolation(admin, org_a, org_b):
    from tests.bugfix.acad_people_helpers import make_year
    from academics.models import Grade
    y = make_year(org_b, '2025-26')
    Grade.objects.create(number=5, name='Class 5', academic_year=y)
    FeeHead.all_objects.create(organization=org_b, name='Tuition', code='TUI')
    r = upload(admin, sheet('fee_structures', [fs()]))
    assert r.data['totals']['errors'] == 1 and r.data['totals']['create'] == 0


# ===================================================================== leave_types_policies
def lt(**kw):
    return {'kind': 'leave_type', 'name': 'Casual Leave', 'code': 'CL', **kw}


def lp(**kw):
    return {'kind': 'leave_policy', 'name': 'CL 2025', 'leave_type': 'CL', 'annual_quota': '12',
            'effective_from': '2025-01-01', **kw}


def test_leave_types_policies_flow_and_idempotence(admin, org_a):
    Designation.all_objects.create(organization=org_a, name='Teacher', code='TCH')
    rows = [lt(is_paid='Yes', max_consecutive_days='3', applicable_gender='all', color='#abcdef'),
            lt(name='Maternity Leave', code='ML', applicable_gender='female', requires_document='Yes'),
            lp(designations='Teacher', carryforward_type='partial', max_carryforward_days='5', accrual_type='monthly'),
            lp(name='ML 2025', leave_type='Maternity Leave', annual_quota='180', proration_method='none')]
    r = upload(admin, sheet('leave_types_policies', rows))
    assert r.data['totals']['errors'] == 0, r.data['issues']
    commit_all(admin, r.data['id'])
    cl = LeaveType.all_objects.get(organization=org_a, code='CL')
    assert cl.color == '#ABCDEF' and cl.max_consecutive_days == 3
    p = LeavePolicy.objects.get(name='CL 2025')
    assert p.annual_quota == Decimal('12.0') and not p.applicable_to_all
    assert list(p.applicable_designations.values_list('code', flat=True)) == ['TCH']
    assert LeavePolicy.objects.get(name='ML 2025').applicable_to_all
    from hr.models import LeaveBalance
    assert not LeaveBalance.objects.exists()
    r2 = upload(admin, sheet('leave_types_policies', rows))
    assert r2.data['totals']['unchanged'] == 4
    rows[2]['annual_quota'] = '10'
    r3 = upload(admin, sheet('leave_types_policies', rows))
    assert r3.data['totals']['update'] == 1
    commit_all(admin, r3.data['id'])
    assert LeavePolicy.objects.get(name='CL 2025').annual_quota == Decimal('10.0')
    assert LeavePolicy.objects.count() == 2 and LeaveType.all_objects.filter(organization=org_a).count() == 2


def test_leave_validation(admin):
    rows = [lt(), lt(code=''), lt(name='X', code='X', color='red'),
            lp(leave_type='Nope'), lp(name='no quota', annual_quota=''),
            lp(name='p3', designations='Ghost'), lp(name='p4', effective_to='2024-01-01'),
            lt(name='Dup', code='CL')]
    errs = issues(upload(admin, sheet('leave_types_policies', rows)))
    assert {k[1] for k in errs} >= {3, 4, 5, 6, 7, 8}
    assert 'Ghost' in errs[('leave_types_policies', 7)]['errors'][0]['message']


def test_policy_before_type_row_is_an_error_but_db_type_works(admin, org_a):
    r = upload(admin, sheet('leave_types_policies', [lp(), lt()]))
    assert 'was not found' in issues(r)[('leave_types_policies', 2)]['errors'][0]['message']
    commit_all(admin, r.data['id'], valid_only=True)
    r = upload(admin, sheet('leave_types_policies', [lp()]))
    assert r.data['totals']['errors'] == 0 and r.data['totals']['create'] == 1


def test_leave_tenant_isolation(admin, org_a, org_b):
    LeaveType.all_objects.create(organization=org_b, name='Casual Leave', code='CL')
    r = upload(admin, sheet('leave_types_policies', [lp()]))
    assert r.data['totals']['errors'] == 1           # org B's type is invisible
    r = upload(admin, sheet('leave_types_policies', [lt()]))
    assert r.data['totals']['create'] == 1


# ===================================================================== whole workbook
def test_full_workbook_commit_and_second_upload_unchanged(admin, org_a):
    sheets = merge(
        YEAR, CLASSES, heads_sheet(),
        sheet('fee_structures', [fs(fee_name='Tuition Fee'), fs(grade='Class 6', fee_name='Tuition Fee', amount='13000')]),
        sheet('exam_types_grading', [{'kind': 'exam_type', 'name': 'Annual', 'code': 'AN'}] + GOOD_BANDS
              + [{'kind': 'setting', 'name': 'report_card_language', 'value': 'en_hi'}]),
        sheet('leave_types_policies', [lt(), lp()]))
    r = upload(admin, sheets)
    assert r.data['totals']['errors'] == 0, r.data['issues']
    commit_all(admin, r.data['id'])
    assert FeeStructure.objects.count() == 2 and FeeHead.all_objects.filter(organization=org_a).count() == 1
    assert GradeRange.objects.count() == 4 and ExamType.all_objects.filter(organization=org_a).count() == 1
    assert SchoolSettings.all_objects.get(organization=org_a).report_card_language == 'en_hi'
    assert LeavePolicy.objects.count() == 1
    r2 = upload(admin, sheets)
    t = r2.data['totals']
    assert t['create'] == 0 and t['update'] == 0 and t['unchanged'] == t['total'] > 0
    commit_all(admin, r2.data['id'])
    assert FeeStructure.objects.count() == 2 and GradeRange.objects.count() == 4
