import io
from unittest import mock

import pytest
from openpyxl import load_workbook

from academics.models import AcademicYear, Grade, Section, Subject
from hr.models import Department, Holiday
from tenants.models import AuditLog
from .helpers import (BASE, CLASS_COLS, HOLIDAY_COLS, SUBJECT_COLS, YEAR_COLS, commit_all, csv_upload, full_sheets,
                      upload)


@pytest.fixture
def admin(org_a, make_client):
    return make_client(org_a, 'school_admin')


def run_url(rid, tail=''):
    return f'{BASE}runs/{rid}/{tail}'


# ------------------------------------------------------------------ validation
def test_validate_only_writes_nothing_and_counts(admin, org_a):
    r = upload(admin)
    assert r.status_code == 201, r.data
    assert r.data['order'] == ['academic_year', 'classes_sections', 'subjects', 'holidays']
    d = r.data['datasets']
    assert d['academic_year']['create'] == 1
    assert d['classes_sections']['create'] == 3 and d['classes_sections']['errors'] == 0
    assert d['subjects']['create'] == 2 and d['subjects']['errors'] == 0   # grades resolved from the same workbook
    assert d['holidays']['create'] == 2
    assert not AcademicYear.all_objects.filter(organization=org_a).exists()
    assert not Subject.all_objects.filter(organization=org_a).exists()


def test_required_choice_and_row_errors_are_plain(admin):
    sheets = {'Academic Years': (YEAR_COLS, [['', '2025-04-01', '2026-03-31', '', ''],
                                             ['Y2', '2025-04-01', '2026-03-31', '', 'bogus'],
                                             ['Y3', '2026-04-01', '2025-03-31', '', '']])}
    r = upload(admin, sheets)
    by_row = {i['row']: i for i in r.data['issues']}
    assert by_row[2]['errors'][0] == {'column': 'name', 'message': 'Academic year is required.'}
    assert 'Choose one of' in by_row[3]['errors'][0]['message']
    assert 'after the start date' in by_row[4]['errors'][0]['message']
    assert r.data['totals']['errors'] == 3


def test_unresolved_cross_sheet_dependency_is_an_error(admin):
    sheets = {'Classes and Sections': (CLASS_COLS, [['2099-00', 'Class 5', '', 'A', '', '', '']]),
              'Subjects': (SUBJECT_COLS, [['MATH', 'Maths', 'Class 9', '', '']])}
    r = upload(admin, sheets)
    msgs = {i['sheet']: i['errors'][0]['message'] for i in r.data['issues']}
    assert 'was not found' in msgs['classes_sections'] and '2099-00' in msgs['classes_sections']
    assert 'Class "Class 9" was not found' in msgs['subjects']


def test_blank_year_without_any_year_errors(admin):
    r = upload(admin, {'Classes and Sections': (CLASS_COLS, [['', 'Class 5', '', 'A', '', '', '']])})
    assert 'No academic year' in r.data['issues'][0]['errors'][0]['message']


def test_duplicate_natural_key_errors_later_row(admin):
    sheets = {'Subjects': (SUBJECT_COLS, [['MATH', 'Maths', '', '', ''], ['math ', 'Maths again', '', '', '']]),
              'Holidays': (HOLIDAY_COLS, [['Diwali', '2025-10-20', '', '', '', '', '', ''],
                                          ['DIWALI', '2025-10-20', '', '', '', '', '', '']])}
    r = upload(admin, sheets)
    errs = {(i['sheet'], i['row']): i['errors'][0]['message'] for i in r.data['issues']}
    assert ('subjects', 3) in errs and 'Duplicate of row 2' in errs[('subjects', 3)]
    assert ('subjects', 2) not in errs
    assert ('holidays', 3) in errs and ('holidays', 2) not in errs


def test_only_one_current_year_in_file(admin):
    sheets = {'Academic Years': (YEAR_COLS, [['A', '2025-04-01', '2026-03-31', 'Yes', ''],
                                             ['B', '2026-04-01', '2027-03-31', 'Yes', '']])}
    r = upload(admin, sheets)
    assert r.data['issues'][0]['row'] == 3 and 'Only one academic year' in r.data['issues'][0]['errors'][0]['message']


def test_holiday_validations(admin):
    sheets = {'Holidays': (HOLIDAY_COLS, [['Long', '2025-01-01', '2025-06-01', '', '', '', '', ''],
                                          ['Back', '2025-02-02', '2025-02-01', '', '', '', '', ''],
                                          ['Dept', '2025-03-03', '', '', '', 'Ghost Dept', '', '']])}
    r = upload(admin, sheets)
    msgs = {i['row']: i['errors'][0]['message'] for i in r.data['issues']}
    assert '62 days' in msgs[2] and 'cannot be before' in msgs[3] and 'Ghost Dept' in msgs[4]


# ------------------------------------------------------------------ commit
def test_commit_creates_everything_in_order(admin, org_a):
    r = upload(admin)
    done = commit_all(admin, r.data['id'])
    assert done.data['status'] == 'done'
    year = AcademicYear.all_objects.get(organization=org_a, name='2025-26')
    assert year.is_current and year.status == 'active'
    assert Grade.objects.filter(academic_year=year).count() == 2
    assert {g.number for g in Grade.objects.filter(academic_year=year)} == {5, 6}
    assert Section.objects.filter(academic_year=year).count() == 3
    assert Section.objects.get(grade__number=5, name='A').room_number == '101'
    math = Subject.all_objects.get(organization=org_a, code='MATH')
    assert math.grades.count() == 2
    assert Holiday.all_objects.filter(organization=org_a, name='Diwali').count() == 3
    assert Holiday.all_objects.get(organization=org_a, name='Diwali', date='2025-10-21').holiday_type == 'religious'
    assert done.data['commit']['summary']['classes_sections']['created'] == 3


def test_second_identical_upload_is_all_unchanged(admin, org_a):
    commit_all(admin, upload(admin).data['id'])
    r2 = upload(admin)
    totals = r2.data['totals']
    assert totals['create'] == 0 and totals['update'] == 0 and totals['unchanged'] == totals['total'] > 0
    commit_all(admin, r2.data['id'])
    assert Section.objects.filter(academic_year__organization=org_a).count() == 3
    assert Subject.all_objects.filter(organization=org_a).count() == 2


def test_update_by_natural_key_and_never_deletes(admin, org_a):
    commit_all(admin, upload(admin).data['id'])
    sheets = {'Subjects': (SUBJECT_COLS, [['math', 'Advanced Maths', '', 'new desc', '']]),
              'Holidays': (HOLIDAY_COLS, [['Founders Day', '2025-12-01', '', 'vacation', '', '', '', '']])}
    r = upload(admin, sheets)
    assert r.data['datasets']['subjects']['update'] == 1 and r.data['datasets']['holidays']['update'] == 1
    commit_all(admin, r.data['id'])
    assert Subject.all_objects.filter(organization=org_a).count() == 2      # ENG still there
    assert Subject.all_objects.get(organization=org_a, code='MATH').name == 'Advanced Maths'
    assert Subject.all_objects.get(organization=org_a, code='MATH').grades.count() == 2   # links kept
    assert Holiday.all_objects.get(organization=org_a, name='Founders Day').holiday_type == 'vacation'
    assert Holiday.all_objects.filter(organization=org_a).count() == 4      # Diwali x3 kept
    assert Section.objects.filter(academic_year__organization=org_a).count() == 3


def test_current_year_switch(admin, org_a):
    commit_all(admin, upload(admin).data['id'])
    sheets = {'Academic Years': (YEAR_COLS, [['2026-27', '2026-04-01', '2027-03-31', 'Yes', 'planning']])}
    commit_all(admin, upload(admin, sheets).data['id'])
    assert AcademicYear.all_objects.filter(organization=org_a, is_current=True).count() == 1
    assert AcademicYear.all_objects.get(organization=org_a, is_current=True).name == '2026-27'


def test_errors_block_commit_unless_valid_only(admin, org_a):
    sheets = {'Subjects': (SUBJECT_COLS, [['MATH', 'Maths', '', '', ''], ['', 'No code', '', '', '']])}
    r = upload(admin, sheets)
    blocked = admin.post(run_url(r.data['id'], 'commit/'), {}, format='json')
    assert blocked.status_code == 409 and blocked.data['code'] == 'has_errors'
    assert not Subject.all_objects.filter(organization=org_a).exists()
    done = commit_all(admin, r.data['id'], valid_only=True)
    assert Subject.all_objects.filter(organization=org_a).count() == 1
    assert done.data['commit']['summary']['subjects'] == {'created': 1, 'updated': 0, 'unchanged': 0, 'failed': 0, 'skipped': 1}


def test_bad_row_at_apply_time_does_not_block_others(admin, org_a):
    from onboarding.datasets.subjects import SubjectsDataset
    real = SubjectsDataset.apply_row

    def flaky(self, ctx, row):
        if row.values['code'] == 'ENG':
            raise RuntimeError('boom')
        return real(self, ctx, row)

    r = upload(admin, {'Subjects': (SUBJECT_COLS, [['ENG', 'English', '', '', ''], ['MATH', 'Maths', '', '', '']])})
    with mock.patch.object(SubjectsDataset, 'apply_row', flaky):
        done = commit_all(admin, r.data['id'])
    assert done.data['commit']['summary']['subjects']['failed'] == 1
    assert Subject.all_objects.filter(organization=org_a, code='MATH').exists()
    assert not Subject.all_objects.filter(organization=org_a, code='ENG').exists()
    detail = admin.get(run_url(r.data['id'], '?status=error')).data
    assert detail['rows']['count'] == 1 and detail['rows']['results'][0]['commit'] == 'failed'
    rep = admin.get(run_url(r.data['id'], 'errors/'))
    assert rep.status_code == 200


def test_chunked_resume_and_offsets(admin, org_a):
    r = upload(admin)
    rid = r.data['id']
    total = r.data['totals']['total']
    a = admin.post(run_url(rid, 'commit/'), {'limit': 3}, format='json').data
    assert a['next_offset'] == 3 and not a['done'] and a['total'] == total
    # a client that lost the response replays offset 0: no double work or counting
    again = admin.post(run_url(rid, 'commit/'), {'limit': 3, 'offset': 0}, format='json').data
    assert again['next_offset'] == 3 and again['rows'] == []
    assert admin.post(run_url(rid, 'commit/'), {'offset': 99}, format='json').status_code == 400
    last = commit_all(admin, rid)
    assert last.data['status'] == 'done'
    assert admin.post(run_url(rid, 'commit/'), {}, format='json').data['done'] is True
    detail = admin.get(run_url(rid)).data
    assert sum(c['created'] for c in detail['commit']['summary'].values()) == total
    assert Section.objects.filter(academic_year__organization=org_a).count() == 3


def test_chunk_in_progress_lock(admin):
    from django.utils import timezone
    from onboarding.models import OnboardingRun
    r = upload(admin)
    OnboardingRun.all_objects.filter(pk=r.data['id']).update(chunk_started_at=timezone.now())
    resp = admin.post(run_url(r.data['id'], 'commit/'), {}, format='json')
    assert resp.status_code == 409 and resp.data['code'] == 'chunk_in_progress'


def test_per_dataset_csv_flow(admin, org_a):
    r = admin.post(BASE + 'runs/', {'file': csv_upload('Subject code *,Subject name *\nPHY,Physics\n'),
                                    'dataset': 'subjects'}, format='multipart')
    assert r.data['order'] == ['subjects']
    commit_all(admin, r.data['id'])
    assert Subject.all_objects.filter(organization=org_a, code='PHY').exists()


def test_class_teacher_unknown_is_warning_not_error(admin, org_a):
    sheets = {'Academic Years': (YEAR_COLS, [['Y', '2025-04-01', '2026-03-31', 'Yes', '']]),
              'Classes and Sections': (CLASS_COLS, [['Y', 'Class 1', '', 'A', 'EMP-404', '', '']])}
    r = upload(admin, sheets)
    assert r.data['datasets']['classes_sections']['errors'] == 0
    assert r.data['datasets']['classes_sections']['warnings'] == 1


def test_class_teacher_resolved_by_username(admin, org_a, make_client):
    teacher = make_client(org_a, 'school_staff')
    sheets = {'Academic Years': (YEAR_COLS, [['Y', '2025-04-01', '2026-03-31', 'Yes', '']]),
              'Classes and Sections': (CLASS_COLS, [['Y', 'Class 1', '', 'A', teacher.user.username, '', '']])}
    commit_all(admin, upload(admin, sheets).data['id'])
    assert Section.objects.get(grade__number=1).class_teacher_id == teacher.profile.id


def test_nursery_and_kg_class_numbers(admin, org_a):
    sheets = {'Academic Years': (YEAR_COLS, [['Y', '2025-04-01', '2026-03-31', 'Yes', '']]),
              'Classes and Sections': (CLASS_COLS, [['', 'Nursery', '', 'A', '', '', ''], ['', 'KG', '', 'A', '', '', ''],
                                                    ['', 'Mystery', '', 'A', '', '', '']])}
    r = upload(admin, sheets)
    assert r.data['datasets']['classes_sections']['errors'] == 1
    assert 'Class number' in r.data['issues'][0]['errors'][0]['message']
    commit_all(admin, r.data['id'], valid_only=True)
    assert sorted(Grade.objects.values_list('number', flat=True)) == [-3, -1]


# ------------------------------------------------------------------ error report / cancel / audit / list
def test_error_report_roundtrip_fixable(admin, org_a):
    r = upload(admin, {'Subjects': (SUBJECT_COLS, [['MATH', 'Maths', 'Class 9', '', ''], ['ENG', 'English', '', '', '']])})
    rep = admin.get(run_url(r.data['id'], 'errors/'))
    wb = load_workbook(io.BytesIO(rep.content))
    ws = wb['Subjects']
    assert [c.value for c in ws[1]][:2] == ['Subject code *', 'Subject name *']
    assert ws[1][5].value == 'What to fix' and ws.max_row == 2 and 'Class 9' in ws[2][5].value
    # fix + re-upload the report itself: the extra columns are ignored silently
    ws['C2'] = ''
    out = io.BytesIO()
    wb.save(out)
    from django.core.files.uploadedfile import SimpleUploadedFile
    r2 = admin.post(BASE + 'runs/', {'file': SimpleUploadedFile('fix.xlsx', out.getvalue())}, format='multipart')
    assert r2.data['totals']['errors'] == 0 and not r2.data['ignored_columns']


def test_no_errors_means_404_report(admin):
    r = upload(admin)
    assert admin.get(run_url(r.data['id'], 'errors/')).status_code == 404


def test_cancel_and_cannot_commit_after(admin, org_a):
    r = upload(admin)
    assert admin.delete(run_url(r.data['id'])).status_code == 204
    resp = admin.post(run_url(r.data['id'], 'commit/'), {}, format='json')
    assert resp.status_code == 409
    from onboarding.models import OnboardingRun
    run = OnboardingRun.all_objects.get(pk=r.data['id'])
    assert run.status == 'cancelled' and not run.file_data
    done = upload(admin)
    commit_all(admin, done.data['id'])
    assert admin.delete(run_url(done.data['id'])).status_code == 409


def test_file_deleted_after_done(admin):
    from onboarding.models import OnboardingRun
    r = upload(admin)
    commit_all(admin, r.data['id'])
    assert not OnboardingRun.all_objects.get(pk=r.data['id']).file_data


def test_audit_written_counts_only(admin, org_a):
    r = upload(admin)
    commit_all(admin, r.data['id'])
    log = AuditLog.objects.filter(action='import').latest('created_at') if hasattr(AuditLog, 'created_at') else AuditLog.objects.filter(action='import').first()
    extra = log.changes['extra']
    assert extra['feature'] == 'onboarding' and extra['totals']['created'] == r.data['totals']['create']
    assert 'Mathematics' not in str(log.changes)


def test_detail_paging_and_filters(admin):
    r = upload(admin)
    d = admin.get(run_url(r.data['id'], '?dataset=classes_sections&page_size=2&page=2')).data
    assert d['rows']['count'] == 3 and len(d['rows']['results']) == 1
    assert admin.get(run_url(r.data['id'], '?page=x')).status_code == 400
    assert admin.get(BASE + 'runs/').data['count'] == 1


def test_datasets_endpoint_status(admin, org_a):
    d = admin.get(BASE + 'datasets/').data['datasets']
    by = {x['key']: x for x in d}
    keys = [x['key'] for x in d]
    assert keys[0] == 'academic_year' and keys.index('academic_year') < keys.index('classes_sections')
    assert by['classes_sections']['dependencies_met'] is False
    assert by['classes_sections']['missing_dependencies'] == ['academic_year']
    assert by['subjects']['columns'][0]['required'] is True
    commit_all(admin, upload(admin).data['id'])
    by = {x['key']: x for x in admin.get(BASE + 'datasets/').data['datasets']}
    assert by['academic_year']['existing_count'] == 1 and by['classes_sections']['dependencies_met'] is True
    assert by['subjects']['last_import']['created'] == 2
