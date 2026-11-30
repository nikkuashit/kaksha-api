import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from workflows.models import ApprovalStep, ApprovalWorkflow, Request, RequestType
from .ops_b_helpers import link_parent, make_student

URL = '/workflows/'


def _rtype(slug='tc', roles=None, steps=(('school_staff', 1), ('school_admin', 2))):
    wf = ApprovalWorkflow.objects.create(name=f'wf-{slug}', slug=f'wf-{slug}')
    for role, order in steps:
        ApprovalStep.objects.create(workflow=wf, name=f'{role}-{order}', step_order=order, approver_role=role)
    return RequestType.objects.create(name=slug, slug=slug, allowed_roles=roles or [], approval_workflow=wf)


@pytest.mark.django_db
def test_disallowed_request_type_and_students(org_a, org_b, make_client):
    rt_parent_only = _rtype('p', roles=['parent'])
    rt_open = _rtype('o')
    student_client = make_client(org_a, 'student')
    r = student_client.post(URL + 'requests/', {'request_type': str(rt_parent_only.id), 'title': 't', 'description': 'd'},
                            format='json')
    assert r.status_code == 400, r.content

    parent = make_client(org_a, 'parent')
    mine, other, foreign = make_student(org_a), make_student(org_a), make_student(org_b)
    link_parent(parent, org_a, mine)
    for sid in (other.id, foreign.id):
        r = parent.post(URL + 'requests/', {'request_type': str(rt_open.id), 'title': 't', 'description': 'd',
                                            'students': [str(sid)]}, format='json')
        assert r.status_code == 400, r.content
    r = parent.post(URL + 'requests/', {'request_type': str(rt_open.id), 'title': 't', 'description': 'd',
                                        'students': [str(mine.id)]}, format='json')
    assert r.status_code == 201, r.content
    assert Request.all_objects.get(request_number=r.json()['request_number']).organization_id == org_a.id


@pytest.mark.django_db
def test_approval_state_and_order(org_a, make_client):
    rt = _rtype('o')
    parent = make_client(org_a, 'parent')
    teacher = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    r = parent.post(URL + 'requests/', {'request_type': str(rt.id), 'title': 't', 'description': 'd'}, format='json')
    rid = r.json()['id']
    # draft: approval rows exist but cannot be approved
    assert admin.post(f'{URL}requests/{rid}/approve/', {'action': 'approve'}, format='json').status_code == 400
    assert parent.post(f'{URL}requests/{rid}/submit/').status_code == 200
    # step 2 (admin) before step 1 (staff)
    r2 = admin.post(f'{URL}requests/{rid}/approve/', {'action': 'approve'}, format='json')
    assert r2.status_code == 400
    assert teacher.post(f'{URL}requests/{rid}/approve/', {'action': 'approve'}, format='json').status_code == 200
    assert admin.post(f'{URL}requests/{rid}/approve/', {'action': 'approve'}, format='json').status_code == 200
    assert Request.all_objects.get(pk=rid).status == 'approved'

    # cancelled requests cannot be approved
    r = parent.post(URL + 'requests/', {'request_type': str(rt.id), 'title': 't', 'description': 'd'}, format='json')
    rid2 = r.json()['id']
    parent.post(f'{URL}requests/{rid2}/submit/')
    assert parent.post(f'{URL}requests/{rid2}/cancel/').status_code == 200
    assert teacher.post(f'{URL}requests/{rid2}/approve/', {'action': 'approve'}, format='json').status_code == 400


@pytest.mark.django_db
def test_owner_cannot_patch_status(org_a, make_client):
    rt = _rtype('o')
    parent = make_client(org_a, 'parent')
    r = parent.post(URL + 'requests/', {'request_type': str(rt.id), 'title': 't', 'description': 'd'}, format='json')
    rid = r.json()['id']
    parent.patch(f'{URL}requests/{rid}/', {'status': 'approved', 'title': 'new'}, format='json')
    obj = Request.all_objects.get(pk=rid)
    assert obj.status == 'draft'
    parent.post(f'{URL}requests/{rid}/submit/')
    assert parent.patch(f'{URL}requests/{rid}/', {'title': 'again'}, format='json').status_code == 400


@pytest.mark.django_db
def test_attachment_validation(org_a, make_client):
    rt = _rtype('o')
    parent = make_client(org_a, 'parent')
    rid = parent.post(URL + 'requests/', {'request_type': str(rt.id), 'title': 't', 'description': 'd'},
                      format='json').json()['id']
    path = f'{URL}requests/{rid}/add_attachment/'
    for name in ('evil.exe', 'x.html', 'x.svg'):
        r = parent.post(path, {'file': SimpleUploadedFile(name, b'<script>')}, format='multipart')
        assert r.status_code == 400, name
    big = SimpleUploadedFile('big.pdf', b'0' * (11 * 1024 * 1024))
    assert parent.post(path, {'file': big}, format='multipart').status_code == 400
    ok = SimpleUploadedFile('ok.pdf', b'%PDF-1.4')
    assert parent.post(path, {'file': ok}, format='multipart').status_code == 201


@pytest.mark.django_db
def test_requests_isolated_between_schools(org_a, org_b, make_client):
    rt = _rtype('o')
    pb = make_client(org_b, 'parent')
    rid = pb.post(URL + 'requests/', {'request_type': str(rt.id), 'title': 't', 'description': 'd'},
                  format='json').json()['id']
    admin_a = make_client(org_a, 'school_admin')
    admin_b = make_client(org_b, 'school_admin')
    body = admin_a.get(URL + 'requests/').json()
    rows = body['results'] if isinstance(body, dict) else body
    assert rows == []
    assert admin_a.get(f'{URL}requests/{rid}/').status_code == 404
    assert admin_a.post(f'{URL}requests/{rid}/bypass/', {'reason': 'long enough reason'}, format='json').status_code == 404
    stats = admin_a.get(URL + 'requests/stats/').json()
    assert stats['total'] == 0
    assert admin_b.get(f'{URL}requests/{rid}/').status_code == 200
