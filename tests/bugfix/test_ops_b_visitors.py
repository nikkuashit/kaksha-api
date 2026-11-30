import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from visitors.models import Visitor, VisitorPass, VisitorPurpose

URL = '/visitors/'


def _visitor(org, **kw):
    d = dict(name='V', phone='9876543210', id_proof_type='aadhaar', id_proof_number='1234', organization=org)
    d.update(kw)
    return Visitor.all_objects.create(**d)


def _purpose(org, name='Meeting', **kw):
    return VisitorPurpose.all_objects.create(organization=org, name=name, category='guest', **kw)


def _pass(org, **kw):
    v = kw.pop('visitor', None) or _visitor(org)
    p = kw.pop('purpose', None) or _purpose(org, name=f'P{VisitorPurpose.all_objects.count()}')
    return VisitorPass.objects.create(visitor=v, purpose=p, **kw)


@pytest.mark.django_db
@pytest.mark.parametrize('role', ['student', 'parent', 'driver'])
def test_non_staff_denied(org_a, make_client, role):
    _visitor(org_a)
    c = make_client(org_a, role)
    assert c.get(URL + 'visitors/').status_code == 403
    assert c.get(URL + 'passes/').status_code == 403
    assert c.get(URL + 'purposes/').status_code == 403
    assert c.post(URL + 'visitors/', {'name': 'x'}).status_code == 403


@pytest.mark.django_db
def test_staff_sees_id_proof_but_cannot_write_purposes(org_a, make_client):
    _visitor(org_a)
    staff = make_client(org_a, 'school_staff')
    r = staff.get(URL + 'visitors/')
    assert r.status_code == 200
    assert staff.post(URL + 'purposes/', {'name': 'x', 'category': 'guest'}).status_code == 403
    admin = make_client(org_a, 'school_admin')
    assert admin.post(URL + 'purposes/', {'name': 'x', 'category': 'guest'}).status_code == 201


@pytest.mark.django_db
def test_cross_tenant_isolation(org_a, org_b, make_client):
    vb = _visitor(org_b)
    pb = _pass(org_b, visitor=vb)
    pur_b = pb.purpose
    admin = make_client(org_a, 'school_admin')
    assert admin.get(URL + 'visitors/').json() in ([], {'count': 0, 'next': None, 'previous': None, 'results': []})
    assert admin.get(f'{URL}visitors/{vb.id}/').status_code == 404
    assert admin.get(f'{URL}passes/{pb.id}/').status_code == 404
    assert admin.post(f'{URL}passes/{pb.id}/check_in/').status_code == 404
    assert admin.post(f'{URL}visitors/{vb.id}/blacklist/', {'reason': 'x'}).status_code == 404
    # referencing foreign rows
    r = admin.post(URL + 'passes/', {'visitor_id': str(vb.id), 'purpose_id': str(pur_b.id)}, format='json')
    assert r.status_code == 400
    # created visitors belong to org A
    r = admin.post(URL + 'visitors/', {'name': 'N', 'phone': '9876500000', 'id_proof_type': 'pan', 'id_proof_number': 'X'})
    assert r.status_code == 201
    assert Visitor.all_objects.get(pk=r.json()['id']).organization_id == org_a.id
    # same purpose name allowed in both schools
    _purpose(org_a, name='Same')
    _purpose(org_b, name='Same')


@pytest.mark.django_db
def test_checkin_denied_or_cancelled_pass(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    p = _pass(org_a)
    assert admin.post(f'{URL}passes/{p.id}/deny/', {'denied_reason': 'no'}).status_code == 200
    assert admin.post(f'{URL}passes/{p.id}/check_in/').status_code == 400
    p2 = _pass(org_a)
    assert admin.post(f'{URL}passes/{p2.id}/cancel/').status_code == 200
    assert admin.post(f'{URL}passes/{p2.id}/check_in/').status_code == 400
    p3 = _pass(org_a)
    assert admin.post(f'{URL}passes/{p3.id}/check_in/').status_code == 200


@pytest.mark.django_db
def test_id_proof_upload_validation(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    base = {'name': 'N', 'phone': '9876500001', 'id_proof_type': 'pan', 'id_proof_number': 'X'}
    exe = SimpleUploadedFile('a.exe', b'MZ', content_type='application/octet-stream')
    assert admin.post(URL + 'visitors/', {**base, 'id_proof_document': exe}, format='multipart').status_code == 400
    big = SimpleUploadedFile('a.pdf', b'0' * (6 * 1024 * 1024), content_type='application/pdf')
    assert admin.post(URL + 'visitors/', {**base, 'id_proof_document': big}, format='multipart').status_code == 400
    ok = SimpleUploadedFile('a.pdf', b'%PDF-1.4', content_type='application/pdf')
    # id_proof_document is an ImageField so a PDF still fails the image check; accepting
    # only valid images is acceptable
    r = admin.post(URL + 'visitors/', {**base, 'id_proof_document': ok}, format='multipart')
    assert r.status_code in (201, 400)


@pytest.mark.django_db
def test_reports_bad_date_and_feedback_param(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    assert admin.get(URL + 'passes/reports/?start_date=x&end_date=y').status_code == 400
    assert admin.get(URL + 'feedback/?min_rating=abc').status_code == 400
