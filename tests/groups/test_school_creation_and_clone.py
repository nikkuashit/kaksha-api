"""POST /groups/<id>/schools/: create + clone config only + rollback + isolation."""
from datetime import date
from decimal import Decimal
from unittest import mock

import pytest
from rest_framework.test import APIClient

from academics.models import (
    AcademicYear, ExamType, Grade, GradeRange, GradingScale, SchoolSettings, Section, Student,
)
from fees.models import FeeStructure, FeeType, StudentFee
from fees.models_heads import FeeHead, ReceiptTemplate
from hr.models import Holiday, LeavePolicy, LeaveType
from tenants.models import Organization
from tests.groups.conftest import seed_school

PAYLOAD = {'name': 'New Branch', 'slug': 'new-branch', 'email': 'branch@example.com', 'phone': '9876543210',
           'admin_email': 'principal@new-branch.example'}


@pytest.fixture
def source(g1a):
    """A fully configured school with people/fees/marks alongside its config."""
    ay, section, studs = seed_school(g1a, 3, paid=Decimal('100'))
    FeeHead.all_objects.create(organization=g1a, name='Bus', code='BUS', kind='transport')
    scale = GradingScale.all_objects.create(organization=g1a, name='10pt', is_default=True)
    GradeRange.objects.create(grading_scale=scale, grade='A', min_percentage=80, max_percentage=100)
    Holiday.all_objects.create(organization=g1a, name='Diwali', date=date(2026, 11, 8))
    lt = LeaveType.all_objects.create(organization=g1a, name='Casual', code='CL')
    LeavePolicy.objects.create(name='CL policy', leave_type=lt, annual_quota=12, effective_from=date(2026, 4, 1))
    ReceiptTemplate.all_objects.create(organization=g1a, header_text='Hdr', numbering_prefix='G1R')
    ExamType.all_objects.create(organization=g1a, name='Unit Test', code='UT1')
    SchoolSettings.all_objects.create(organization=g1a, school_name='G1 School A', admission_number_prefix='ZZZ',
                                      report_card_board='cbse', current_academic_year=ay)
    return g1a


def _url(g):
    return f'/groups/{g.id}/schools/'


@pytest.mark.django_db
class TestCreate:
    def test_owner_creates_school_credentials_work(self, group_client, g1):
        c = group_client(g1, 'owner')
        r = c.post(_url(g1), PAYLOAD, format='json')
        assert r.status_code == 201, r.content
        body = r.json()
        assert body['school']['slug'] == 'new-branch' and body['school']['subscription_status'] == 'trial'
        assert r['Cache-Control'] == 'no-store'
        org = Organization.objects.get(slug='new-branch')
        assert org.group_id == g1.id and org.email == 'branch@example.com'
        assert org.school.phone == '9876543210'
        admin = body['admin']
        assert admin['username'] == 'admin_new-branch' and admin['must_change_password'] is True
        # the credentials log in, and the account is forced to change password
        login = APIClient().post('/auth/login/', {'username': admin['username'], 'password': admin['password']},
                                 format='json', HTTP_X_ORG_SLUG='new-branch')
        assert login.status_code == 200, login.content
        assert login.json()['user']['must_change_password'] is True
        assert login.json()['user']['organization']['slug'] == 'new-branch'
        assert AcademicYear.all_objects.filter(organization=org, is_current=True).exists()
        assert SchoolSettings.all_objects.filter(organization=org).exists()
        # credentials are NOT retrievable afterwards
        assert 'password' not in c.get('/groups/mine/').content.decode()
        # owner can now work inside it
        c2 = group_client(g1, 'owner', slug='new-branch')
        assert c2.get('/academics/students/').status_code == 200

    def test_custom_admin_username(self, group_client, g1):
        r = group_client(g1, 'owner').post(_url(g1), {**PAYLOAD, 'admin_username': 'boss1'}, format='json')
        assert r.json()['admin']['username'] == 'boss1'

    def test_viewer_and_outsiders_forbidden(self, group_client, g1, g2):
        assert group_client(g1, 'viewer').post(_url(g1), PAYLOAD, format='json').status_code == 403
        assert group_client(g2, 'owner').post(_url(g1), PAYLOAD, format='json').status_code == 404
        assert not Organization.objects.filter(slug='new-branch').exists()

    def test_super_admin_can(self, super_client, g1):
        assert super_client.post(_url(g1), PAYLOAD, format='json').status_code == 201

    @pytest.mark.parametrize('slug,msg', [('Bad_Slug', None), ('www', 'reserved'), ('g1a', 'already taken')])
    def test_slug_rules_as_signup(self, group_client, g1, g1a, slug, msg):
        r = group_client(g1, 'owner').post(_url(g1), {**PAYLOAD, 'slug': slug}, format='json')
        assert r.status_code == 400 and 'slug' in r.json()
        if msg:
            assert msg in str(r.json()['slug'])

    def test_taken_username_and_email(self, group_client, g1, make_group_user):
        make_group_user(g1, username='taken')
        c = group_client(g1, 'owner')
        r = c.post(_url(g1), {**PAYLOAD, 'admin_username': 'taken'}, format='json')
        assert r.status_code == 400 and 'admin_username' in r.json()
        assert not Organization.objects.filter(slug='new-branch').exists()

    def test_required_fields(self, group_client, g1):
        r = group_client(g1, 'owner').post(_url(g1), {'name': 'x'}, format='json')
        assert r.status_code == 400 and {'slug', 'email', 'admin_email'} <= set(r.json())

    def test_inactive_group_not_reachable(self, group_client, g1):
        c = group_client(g1, 'owner')
        g1.is_active = False
        g1.save()
        assert c.post(_url(g1), PAYLOAD, format='json').status_code == 404


@pytest.mark.django_db
class TestClone:
    def test_clone_copies_config_only(self, group_client, g1, source):
        before = {m: m.all_objects.count() if hasattr(m, 'all_objects') else m.objects.count()
                  for m in (Student, StudentFee)}
        r = group_client(g1, 'owner').post(
            _url(g1), {**PAYLOAD, 'clone_from': 'g1a', 'clone': [
                'fee_structures', 'fee_heads', 'grading', 'holidays', 'leave_policies', 'settings',
                'receipt_template', 'exam_types']}, format='json')
        assert r.status_code == 201, r.content
        new = Organization.objects.get(slug='new-branch')
        cloned = r.json()['cloned']
        assert cloned['fee_heads'] >= 2 and cloned['fee_structures'] == 1 and cloned['grading'] == 1
        assert cloned['holidays'] == 1 and cloned['leave_policies'] == 1 and cloned['exam_types'] == 1
        # config arrived, owned by the new school
        assert set(FeeHead.all_objects.filter(organization=new).values_list('code', flat=True)) >= {'TUI', 'BUS'}
        assert FeeType.all_objects.filter(organization=new, code='TUI').exists()
        fs = FeeStructure.objects.get(fee_type__organization=new)
        assert fs.amount == Decimal('1000.00') and fs.academic_year.organization_id == new.id
        assert fs.grade.academic_year.organization_id == new.id
        scale = GradingScale.all_objects.get(organization=new)
        assert scale.ranges.count() == 1
        assert Holiday.all_objects.filter(organization=new, name='Diwali').count() == 1
        assert LeavePolicy.objects.filter(leave_type__organization=new, name='CL policy').count() == 1
        assert ReceiptTemplate.all_objects.get(organization=new).numbering_prefix == 'G1R'
        assert ExamType.all_objects.get(organization=new).code == 'UT1'
        st = SchoolSettings.all_objects.get(organization=new)
        assert st.report_card_board == 'cbse' and st.admission_number_prefix == 'ZZZ'
        assert st.school_name == 'New Branch'  # identity is the new school's, not copied
        # NOTHING else: no people, students, fees owed, marks, sections
        assert Student.all_objects.filter(organization=new).count() == 0
        assert StudentFee.objects.filter(student__organization=new).count() == 0
        assert Section.objects.filter(academic_year__organization=new).count() == 0
        from academics.models import Attendance, StudentMark
        assert Attendance.objects.filter(student__organization=new).count() == 0
        assert StudentMark.objects.filter(student__organization=new).count() == 0
        from accounts.models import UserProfile
        assert list(UserProfile.objects.filter(organization=new).values_list('role', flat=True)) == ['school_admin']
        # source untouched
        assert Student.all_objects.filter(organization=source).count() == 3
        assert Student.all_objects.count() + StudentFee.objects.count() >= sum(before.values())
        assert FeeHead.all_objects.filter(organization=source).count() == 2

    def test_clone_subset_only(self, group_client, g1, source):
        r = group_client(g1, 'owner').post(
            _url(g1), {**PAYLOAD, 'clone_from': 'g1a', 'clone': ['holidays']}, format='json')
        assert r.status_code == 201 and r.json()['cloned'] == {'holidays': 1}
        new = Organization.objects.get(slug='new-branch')
        assert not ExamType.all_objects.filter(organization=new).exists()
        assert not FeeHead.all_objects.filter(organization=new, code='BUS').exists()

    def test_clone_from_without_list_copies_everything(self, group_client, g1, source):
        r = group_client(g1, 'owner').post(_url(g1), {**PAYLOAD, 'clone_from': 'g1a'}, format='json')
        assert r.status_code == 201 and set(r.json()['cloned']) == {
            'fee_structures', 'fee_heads', 'grading', 'holidays', 'leave_policies', 'settings',
            'receipt_template', 'exam_types'}

    def test_clone_rollback_on_failure(self, group_client, g1, source):
        from django.contrib.auth.models import User
        c = group_client(g1, 'owner')
        c.raise_request_exception = False
        with mock.patch('academics.models.ExamType.all_objects') as boom:
            boom.filter.return_value.__iter__.side_effect = RuntimeError('boom')
            r = c.post(_url(g1), {**PAYLOAD, 'clone_from': 'g1a', 'clone': ['holidays', 'exam_types']}, format='json')
        assert r.status_code == 500
        assert not Organization.objects.filter(slug='new-branch').exists()
        assert not User.objects.filter(username='admin_new-branch').exists()
        assert not Holiday.all_objects.filter(name='Diwali').exclude(organization=source).exists()
        # and a retry works afterwards
        assert c.post(_url(g1), PAYLOAD, format='json').status_code == 201

    def test_clone_from_other_group_or_ungrouped_rejected(self, group_client, g1, g2a, solo, source):
        c = group_client(g1, 'owner')
        for slug in ('g2a', 'solo', 'nope'):
            r = c.post(_url(g1), {**PAYLOAD, 'clone_from': slug, 'clone': ['holidays']}, format='json')
            assert r.status_code == 400 and 'clone_from' in r.json()
        assert not Organization.objects.filter(slug='new-branch').exists()

    def test_clone_list_without_source_and_unknown_item(self, group_client, g1, source):
        c = group_client(g1, 'owner')
        assert c.post(_url(g1), {**PAYLOAD, 'clone': ['holidays']}, format='json').status_code == 400
        assert c.post(_url(g1), {**PAYLOAD, 'clone_from': 'g1a', 'clone': ['students']},
                      format='json').status_code == 400
        assert not Organization.objects.filter(slug='new-branch').exists()

    def test_owner_of_other_group_cannot_clone_my_school(self, group_client, g1, g2, g2a, source):
        c = group_client(g2, 'owner')
        r = c.post(_url(g2), {**PAYLOAD, 'clone_from': 'g1a'}, format='json')
        assert r.status_code == 400
        assert not Organization.objects.filter(slug='new-branch').exists()
