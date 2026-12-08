"""H8: onboarding run keeps the chosen dataset for commit, and never touches removed students."""
import pytest
from django.utils import timezone

from academics.models import Student
from onboarding import parsing
from onboarding.models import OnboardingRun
from tests.onboarding.helpers import BASE, csv_upload
from tests.onboarding.test_students_parents import (  # noqa: F401
    _fast_hasher, admin, commit, section, sheets, srow, upload,
)

pytestmark = pytest.mark.django_db


def test_dataset_is_persisted_and_used_by_commit(admin, org_a, monkeypatch):
    seen = []
    real = parsing.parse_upload

    def spy(filename, data, dataset_key=None):
        seen.append(dataset_key)
        return real(filename, data, dataset_key)

    monkeypatch.setattr(parsing, 'parse_upload', spy)
    r = admin.post(BASE + 'runs/', {'file': csv_upload('Subject code *,Subject name *\nPHY,Physics\n'),
                                    'dataset': 'subjects'}, format='multipart')
    assert r.status_code == 201, r.data
    assert OnboardingRun.all_objects.get(pk=r.data['id']).dataset == 'subjects'
    c = admin.post(f'{BASE}runs/{r.data["id"]}/commit/', {'limit': 50}, format='json')
    assert c.status_code == 200, c.data
    assert seen == ['subjects', 'subjects']  # upload and commit parse the file the same way


def test_workbook_upload_has_blank_dataset(admin, org_a, section):
    r = upload(admin, sheets([srow()]))
    assert OnboardingRun.all_objects.get(pk=r.data['id']).dataset == ''


def test_removed_student_admission_number_is_a_clear_row_error(admin, org_a, section):
    commit(admin, upload(admin, sheets([srow()])).data['id'])
    st = Student.all_objects.get(organization=org_a, admission_number='A001')
    Student.all_objects.filter(pk=st.pk).update(deleted_at=timezone.now(), first_name='Original')
    r = upload(admin, sheets([srow(first_name='Changed')]))
    d = r.data['datasets']['students']
    assert d['errors'] == 1 and d['create'] == 0 and d['update'] == 0
    msg = ' '.join(i['message'] if 'message' in i else str(i) for i in r.data['issues'])
    assert 'removed student' in msg
    # committing with valid_only must leave the removed student untouched
    commit(admin, r.data['id'], valid_only=True)
    row = Student.all_objects.get(pk=st.pk)
    assert row.first_name == 'Original' and row.deleted_at is not None
    assert Student.all_objects.filter(organization=org_a, admission_number__iexact='A001').count() == 1


def test_apply_row_defends_against_student_removed_after_validation(admin, org_a, section):
    """Validate while the student is live, remove them, then commit: the row fails, nothing is updated."""
    commit(admin, upload(admin, sheets([srow()])).data['id'])
    r = upload(admin, sheets([srow(first_name='Changed')]))
    assert r.data['datasets']['students']['update'] == 1
    st = Student.all_objects.get(organization=org_a, admission_number='A001')
    Student.all_objects.filter(pk=st.pk).update(deleted_at=timezone.now())
    last, _ = commit(admin, r.data['id'])
    row = Student.all_objects.get(pk=st.pk)
    assert row.first_name == 'Asha' and row.deleted_at is not None
    assert last.data['commit']['summary']['students']['failed'] == 1


# ---- 3.9 leave policies may use designations staged in the same workbook ----------------------------

def test_leave_policy_uses_designation_from_same_workbook(admin, org_a):
    from hr.models import Designation, LeavePolicy
    from tests.onboarding.ds_helpers import run
    r, _ = run(admin, {
        'departments_designations': [{'type': 'designation', 'name': 'Lab Assistant', 'code': 'LABA'}],
        'leave_types_policies': [
            {'kind': 'leave_type', 'name': 'Casual Leave', 'code': 'CL'},
            {'kind': 'leave_policy', 'name': 'CL 2025', 'leave_type': 'CL', 'annual_quota': '12',
             'effective_from': '2025-01-01', 'designations': 'Lab Assistant'},
            {'kind': 'leave_policy', 'name': 'CL by code', 'leave_type': 'CL', 'annual_quota': '5',
             'effective_from': '2025-01-01', 'designations': 'laba'},
        ]})
    assert r.data['totals']['errors'] == 0, r.data['issues']
    desig = Designation.all_objects.get(organization=org_a, name='Lab Assistant')
    for name in ('CL 2025', 'CL by code'):
        p = LeavePolicy.objects.get(name=name)
        assert not p.applicable_to_all
        assert list(p.applicable_designations.all()) == [desig]


def test_leave_policy_unknown_designation_still_an_error(admin):
    from tests.onboarding.ds_helpers import run
    r, _ = run(admin, {'leave_types_policies': [
        {'kind': 'leave_type', 'name': 'Casual Leave', 'code': 'CL'},
        {'kind': 'leave_policy', 'name': 'P', 'leave_type': 'CL', 'annual_quota': '1', 'designations': 'Ghost'}]},
        commit=False)
    assert r.data['totals']['errors'] == 1


def test_leave_policy_with_failed_staged_designation_is_an_error(admin):
    """A designation row that itself has errors is not staged, so the policy is not imported."""
    from tests.onboarding.ds_helpers import run
    r, _ = run(admin, {
        'departments_designations': [{'type': 'designation', 'name': 'Bad', 'level': '500'}],
        'leave_types_policies': [
            {'kind': 'leave_type', 'name': 'Casual Leave', 'code': 'CL'},
            {'kind': 'leave_policy', 'name': 'P', 'leave_type': 'CL', 'annual_quota': '1', 'designations': 'Bad'}]},
        commit=False)
    assert any(i['sheet'] == 'leave_types_policies' for i in r.data['issues'])
