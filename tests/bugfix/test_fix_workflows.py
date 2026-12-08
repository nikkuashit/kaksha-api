"""Regression tests: workflows approvals/clearances, cancel, request numbers, bypass (H1, H2, 3.1e, 3.10)."""
import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError

from accounts.models import UserProfile
from workflows.models import (
    ApprovalStep, ApprovalWorkflow, ClearanceType, Request, RequestApproval, RequestClearance,
    RequestHistory, RequestType, can_bypass_approval,
)
from .acad_helpers import make_section, make_student as make_sec_student
from .ops_b_helpers import link_parent, make_student

URL = '/workflows/'
User = get_user_model()


def _rtype(slug, steps, clearance=False, roles=None):
    """steps: list of dicts of ApprovalStep kwargs (step_order assigned in order)."""
    wf = ApprovalWorkflow.objects.create(name=f'wf-{slug}', slug=f'wf-{slug}')
    for i, kw in enumerate(steps, 1):
        ApprovalStep.objects.create(workflow=wf, name=f'step{i}', step_order=i, **kw)
    return RequestType.objects.create(name=slug, slug=slug, allowed_roles=roles or [], approval_workflow=wf,
                                      requires_clearance=clearance)


def _submit(client, rt, **extra):
    r = client.post(URL + 'requests/', {'request_type': str(rt.id), 'title': 't', 'description': 'd', **extra},
                    format='json')
    assert r.status_code == 201, r.content
    rid = r.json()['id']
    assert client.post(f'{URL}requests/{rid}/submit/').status_code == 200
    return rid


def _act(client, rid, action='approve', **body):
    return client.post(f'{URL}requests/{rid}/approve/', {'action': action, **body}, format='json')


def _clear(client, rid, action='clear'):
    return client.post(f'{URL}requests/{rid}/clearance/', {'action': action}, format='json')


def _ct(slug, role, order):
    return ClearanceType.objects.create(name=slug, slug=slug, department=slug, clearance_role=role,
                                        clearance_order=order)


# ---------------------------------------------------------------- H1
@pytest.mark.django_db
def test_h1_denied_clearance_blocks_advance_and_approval(org_a, make_client):
    _ct('library', 'school_staff', 1)
    _ct('accounts', 'school_admin', 2)
    rt = _rtype('tc', [dict(approver_role='school_admin')], clearance=True)
    parent = make_client(org_a, 'parent')
    staff = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    rid = _submit(parent, rt)
    assert Request.all_objects.get(pk=rid).status == 'pending_clearance'

    assert _clear(staff, rid, 'deny').status_code == 200
    assert _clear(admin, rid, 'clear').status_code == 200
    obj = Request.all_objects.get(pk=rid)
    assert obj.status == 'pending_clearance'  # NOT advanced to approval
    assert _act(admin, rid).status_code == 400
    assert Request.all_objects.get(pk=rid).status == 'pending_clearance'

    # the department may later clear it (dues settled): then approval opens
    assert _clear(staff, rid, 'clear').status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'pending_approval'
    assert _act(admin, rid).status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'approved'


@pytest.mark.django_db
def test_h1_legacy_row_with_not_cleared_cannot_be_approved_and_bypass_overrides(org_a, make_client):
    ct = _ct('library', 'school_staff', 1)
    rt = _rtype('tc', [dict(approver_role='school_admin')], clearance=True)
    parent = make_client(org_a, 'parent')
    admin = make_client(org_a, 'school_admin')
    rid = _submit(parent, rt)
    obj = Request.all_objects.get(pk=rid)
    # state produced by the old bug: approval phase reached with a denied clearance
    obj.status = 'pending_approval'
    obj.save()
    RequestClearance.objects.filter(request=obj, clearance_type=ct).update(status='not_cleared')
    assert _act(admin, rid).status_code == 400
    assert Request.all_objects.get(pk=rid).status == 'pending_approval'
    r = admin.post(f'{URL}requests/{rid}/bypass/', {'reason': 'principal override ok'}, format='json')
    assert r.status_code == 200
    assert RequestClearance.objects.get(request=obj).status == 'bypassed'


# ---------------------------------------------------------------- H2
@pytest.mark.django_db
def test_h2_phase_order_and_no_self_approval(org_a, make_client):
    _ct('library', 'school_staff', 1)
    rt = _rtype('tc', [dict(approver_role='school_staff')], clearance=True)
    staff = make_client(org_a, 'school_staff')
    other = make_client(org_a, 'school_staff')
    rid = _submit(staff, rt, )  # staff submits own request
    assert _act(other, rid).status_code == 400  # clearance phase first
    assert _clear(staff, rid).status_code == 403  # no self-clearance
    assert _clear(other, rid).status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'pending_approval'
    assert _act(staff, rid, 'reject').status_code == 403  # no self-approval / self-rejection
    assert _act(staff, rid).status_code == 403
    assert _act(other, rid).status_code == 200


@pytest.mark.django_db
def test_h2_can_reject_requires_comment_and_skip(org_a, make_client):
    rt = _rtype('lv', [dict(approver_role='school_staff', can_reject=False, requires_comment=True),
                       dict(approver_role='school_admin', is_optional=True)])
    parent = make_client(org_a, 'parent')
    staff = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    rid = _submit(parent, rt)
    assert _act(staff, rid, 'reject', comments='no').status_code == 400  # can_reject False
    assert _act(staff, rid).status_code == 400  # comment required
    assert _act(staff, rid, comments='   ').status_code == 400
    assert Request.all_objects.get(pk=rid).status == 'pending_approval'
    assert _act(staff, rid, comments='fine').status_code == 200
    assert _act(admin, rid, 'skip').status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'approved'


@pytest.mark.django_db
def test_h2_specific_user_step(org_a, make_client):
    chosen = make_client(org_a, 'school_staff')
    other = make_client(org_a, 'school_staff')
    rt = _rtype('su', [dict(approver_type='specific_user', approver_user=chosen.user)])
    parent = make_client(org_a, 'parent')
    rid = _submit(parent, rt)
    assert other.get(f'{URL}requests/{rid}/').status_code == 404  # not visible to a bystander
    assert _act(other, rid).status_code in (400, 404)
    assert Request.all_objects.get(pk=rid).status == 'pending_approval'
    assert chosen.get(f'{URL}requests/{rid}/').status_code == 200
    assert _act(chosen, rid).status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'approved'


@pytest.mark.django_db
def test_h2_class_teacher_step(org_a, make_client):
    section = make_section(org_a)
    other_section = make_section(org_a, name='B')
    teacher = make_client(org_a, 'school_staff')
    stranger = make_client(org_a, 'school_staff')
    section.class_teacher = teacher.profile
    section.save()
    other_section.class_teacher = stranger.profile
    other_section.save()
    student = make_sec_student(org_a, section)
    parent = make_client(org_a, 'parent')
    link_parent(parent, org_a, student)
    rt = _rtype('ct', [dict(approver_type='class_teacher')])
    rid = _submit(parent, rt, students=[str(student.id)])
    assert _act(stranger, rid).status_code in (400, 404)
    assert Request.all_objects.get(pk=rid).status == 'pending_approval'
    assert teacher.get(f'{URL}requests/{rid}/').status_code == 200
    assert _act(teacher, rid).status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'approved'


@pytest.mark.django_db
def test_h2_department_step(org_a, make_client):
    from hr.models import Department, EmployeeProfile
    from datetime import date
    dept = Department.objects.create(organization=org_a, name='Science', code='SCI')
    other_dept = Department.objects.create(organization=org_a, name='Arts', code='ART')
    head = make_client(org_a, 'school_staff')
    member = make_client(org_a, 'school_staff')
    wrong_head = make_client(org_a, 'school_staff')
    for c, d, is_head, code in ((head, dept, True, 'E1'), (member, dept, False, 'E2'), (wrong_head, other_dept, True, 'E3')):
        EmployeeProfile.all_objects.update_or_create(
            user=c.user, defaults=dict(organization=org_a, department=d, is_department_head=is_head,
                                       employee_code=code, joining_date=date(2020, 1, 1)))
    rt = _rtype('dp', [dict(approver_type='department', department='science')])
    rid = _submit(make_client(org_a, 'parent'), rt)
    assert _act(member, rid).status_code in (400, 404)
    assert _act(wrong_head, rid).status_code in (400, 404)
    assert _act(head, rid).status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'approved'


@pytest.mark.django_db
def test_h2_parent_step(org_a, make_client):
    student = make_student(org_a)
    guardian = make_client(org_a, 'parent')
    link_parent(guardian, org_a, student)
    unrelated = make_client(org_a, 'parent')
    staff = make_client(org_a, 'school_staff')
    rt = _rtype('pp', [dict(approver_type='parent')])
    # create the request directly: this test is about step resolution, not creation
    submitter = make_client(org_a, 'school_staff')
    req = Request.all_objects.create(organization=org_a, request_type=rt, submitted_by=submitter.user, title='t',
                                     status='pending_approval')
    req.students.add(student)
    step = rt.approval_workflow.steps.get()
    RequestApproval.objects.create(request=req, approval_step=step, status='pending')
    assert _act(unrelated, str(req.id)).status_code in (400, 404)
    assert _act(staff, str(req.id)).status_code in (400, 404)
    assert _act(guardian, str(req.id)).status_code == 200
    req.refresh_from_db()
    assert req.status == 'approved'


# ---- attachments
@pytest.mark.django_db
def test_h2_add_attachment_owner_and_status(org_a, make_client):
    rt = _rtype('at', [dict(approver_role='school_staff')])
    parent = make_client(org_a, 'parent')
    staff = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    rid = _submit(parent, rt)
    path = f'{URL}requests/{rid}/add_attachment/'

    def f():
        return {'file': SimpleUploadedFile('ok.pdf', b'%PDF-1.4')}
    assert staff.post(path, f(), format='multipart').status_code == 403  # visible approver, not owner
    assert parent.post(path, f(), format='multipart').status_code == 201
    assert admin.post(path, f(), format='multipart').status_code == 201
    assert _act(staff, rid).status_code == 200  # -> approved
    assert parent.post(path, f(), format='multipart').status_code == 400
    assert Request.all_objects.get(pk=rid).attachments.count() == 2


# ---------------------------------------------------------------- 3.1e
@pytest.mark.django_db
def test_3_1e_role_helpers_use_central_roles(org_a, make_client):
    from tenants.context import GroupAccess, reset_group_access, set_group_access
    su = User.objects.create_superuser('root-nop', 'r@example.com', 'x')
    assert not hasattr(su, 'profile') or getattr(su, 'profile', None) is None
    assert can_bypass_approval(su) is True  # superuser without profile

    ga = User.objects.create_user('ga-wf', password='x')
    UserProfile(user=ga, role='group_admin', organization=None).save()
    assert can_bypass_approval(ga) is False
    token = set_group_access(GroupAccess(ga.pk, org_a.id, None, 'owner'))
    try:
        assert can_bypass_approval(ga) is True  # acting inside a school
    finally:
        reset_group_access(token)


@pytest.mark.django_db
def test_3_1e_superuser_without_profile_sees_requests_endpoint(org_a, make_client):
    from rest_framework.test import APIClient
    from rest_framework_simplejwt.tokens import RefreshToken
    rt = _rtype('o', [dict(approver_role='school_staff')])
    parent = make_client(org_a, 'parent')
    rid = _submit(parent, rt)
    su = User.objects.create_superuser('root-nop2', 'r2@example.com', 'x')
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(su).access_token}',
                  HTTP_X_ORG_SLUG=org_a.slug)
    r = c.get(f'{URL}requests/{rid}/')
    assert r.status_code == 200, r.content
    r = c.post(f'{URL}requests/{rid}/bypass/', {'reason': 'superuser override!'}, format='json')
    assert r.status_code == 200, r.content


# ---------------------------------------------------------------- 3.10
@pytest.mark.django_db
def test_3_10a_cancel_null_reason(org_a, make_client):
    rt = _rtype('o', [dict(approver_role='school_staff')])
    parent = make_client(org_a, 'parent')
    rid = _submit(parent, rt)
    r = parent.post(f'{URL}requests/{rid}/cancel/', {'reason': None}, format='json')
    assert r.status_code == 200, r.content
    hist = RequestHistory.objects.get(request_id=rid, action='cancelled')
    assert hist.comments == 'Request cancelled by user'
    rid2 = _submit(parent, rt)
    parent.post(f'{URL}requests/{rid2}/cancel/', {'reason': 'changed my mind'}, format='json')
    assert RequestHistory.objects.get(request_id=rid2, action='cancelled').comments == 'changed my mind'


@pytest.mark.django_db
def test_3_10b_cannot_cancel_approved_or_rejected(org_a, make_client):
    rt = _rtype('o', [dict(approver_role='school_staff')])
    parent = make_client(org_a, 'parent')
    staff = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    approved = _submit(parent, rt)
    assert _act(staff, approved).status_code == 200
    rejected = _submit(parent, rt)
    assert _act(staff, rejected, 'reject').status_code == 200
    for rid, st in ((approved, 'approved'), (rejected, 'rejected')):
        assert parent.post(f'{URL}requests/{rid}/cancel/').status_code == 400
        assert admin.post(f'{URL}requests/{rid}/cancel/').status_code == 400
        assert Request.all_objects.get(pk=rid).status == st
    pending = _submit(parent, rt)
    assert parent.post(f'{URL}requests/{pending}/cancel/').status_code == 200


@pytest.mark.django_db
def test_3_10c_request_number_collision_retries(org_a, make_client, monkeypatch):
    rt = _rtype('col', [dict(approver_role='school_staff')])
    parent = make_client(org_a, 'parent')
    first = Request.all_objects.create(organization=org_a, request_type=rt, submitted_by=parent.user, title='a')
    taken = first.request_number
    import random
    seq = iter([int(taken.rsplit('-', 1)[1])] * 3 + [1234])
    monkeypatch.setattr(random, 'randint', lambda a, b: next(seq))
    second = Request.all_objects.create(organization=org_a, request_type=rt, submitted_by=parent.user, title='b')
    assert second.request_number != taken
    assert second.request_number.endswith('-1234')


@pytest.mark.django_db
def test_3_10c_concurrent_collision_is_retried_inside_savepoint(org_a, make_client, monkeypatch):
    """Even when the pre-check misses (a concurrent insert), the unique index violation is retried."""
    rt = _rtype('col2', [dict(approver_role='school_staff')])
    parent = make_client(org_a, 'parent')
    first = Request.all_objects.create(organization=org_a, request_type=rt, submitted_by=parent.user, title='a')
    taken_suffix = int(first.request_number.rsplit('-', 1)[1])
    import random
    seq = iter([taken_suffix, 4321])
    monkeypatch.setattr(random, 'randint', lambda a, b: next(seq))

    real_filter = Request.all_objects.filter
    calls = {'n': 0}

    class _Blind:
        def exists(self):
            return False

    def blind_first_precheck(*a, **kw):
        calls['n'] += 1
        if calls['n'] == 1:
            return _Blind()
        return real_filter(*a, **kw)
    monkeypatch.setattr(Request.all_objects, 'filter', blind_first_precheck)
    second = Request.all_objects.create(organization=org_a, request_type=rt, submitted_by=parent.user, title='b')
    assert second.request_number.endswith('-4321')


@pytest.mark.django_db
def test_3_10d_bypass_previous_status_and_completed_at(org_a, make_client):
    rt = _rtype('o', [dict(approver_role='school_staff')])
    parent = make_client(org_a, 'parent')
    admin = make_client(org_a, 'school_admin')
    rid = _submit(parent, rt)
    Request.all_objects.filter(pk=rid).update(status='submitted')
    r = admin.post(f'{URL}requests/{rid}/bypass/', {'reason': 'principal says so'}, format='json')
    assert r.status_code == 200, r.content
    obj = Request.all_objects.get(pk=rid)
    assert obj.status == 'approved' and obj.completed_at is not None and obj.is_bypassed
    hist = RequestHistory.objects.get(request=obj, action='bypassed')
    assert hist.previous_status == 'submitted' and hist.new_status == 'approved'


@pytest.mark.django_db
def test_3_10e_create_is_atomic(org_a, make_client, monkeypatch):
    rt = _rtype('o', [dict(approver_role='school_staff')], clearance=True)
    _ct('library', 'school_staff', 1)
    parent = make_client(org_a, 'parent')
    parent.raise_request_exception = False

    def boom(*a, **kw):
        raise RuntimeError('history failed')
    monkeypatch.setattr(RequestHistory.objects, 'create', boom)
    try:
        r = parent.post(URL + 'requests/', {'request_type': str(rt.id), 'title': 't', 'description': 'd'},
                        format='json')
    except RuntimeError:
        r = None
    assert Request.all_objects.count() == 0
    assert RequestApproval.objects.count() == 0
    assert RequestClearance.objects.count() == 0
