"""Student certificates: ownership, approval workflow, isolation, numbering."""
from datetime import date, timedelta

import pytest
from django.utils import timezone

from student_certificates.models import (
    Certificate, CertificateRequest, CertificateTemplate, CertificateVerificationLog,
    create_certificate, generate_certificate_number,
)
from tests.bugfix.money_helpers import (
    link_parent, make_grade, make_section, make_student, make_year,
)

pytestmark = pytest.mark.django_db

BODY = '{{student_name}} of {{class}}, father {{father_name}}, {{address}}'


def make_template(org, cert_type='bonafide', **kw):
    return CertificateTemplate.objects.create(
        organization=org, name=cert_type, certificate_type=cert_type,
        body_template=BODY, number_prefix='BON-', **kw)


def make_kid(org):
    section = make_section(make_grade(make_year(org)))
    return make_student(org, section)


@pytest.fixture
def tpl(org_a):
    return make_template(org_a)


@pytest.fixture
def kid(org_a):
    return make_kid(org_a)


def results(resp):
    data = resp.json()
    return data['results'] if isinstance(data, dict) and 'results' in data else data


def issue(admin, kid, tpl):
    return admin.post('/certificates/certificates/issue/',
                      {'student_id': str(kid.id), 'template_id': str(tpl.id)}, format='json')


def test_issue_certificate_works(org_a, make_client, kid, tpl):
    admin = make_client(org_a, 'school_admin')
    r = issue(admin, kid, tpl)
    assert r.status_code == 201, r.content
    body = r.json()
    assert body['qr_code_image'] and body['certificate_number']
    assert body['content_data']['class']  # real section/grade relation is used


def test_issue_includes_parent_names_and_address(org_a, make_client, kid, tpl):
    pc = make_client(org_a, 'parent')
    link_parent(org_a, pc.profile, kid)
    admin = make_client(org_a, 'school_admin')
    data = issue(admin, kid, tpl).json()['content_data']
    assert data['father_name'] == 'Par Ent'
    assert 'c' in data['address']


def test_issue_requires_staff_role(org_a, make_client, kid, tpl):
    for role in ('parent', 'student'):
        assert issue(make_client(org_a, role), kid, tpl).status_code == 403
    # is_staff flag grants nothing to a parent
    assert issue(make_client(org_a, 'parent', is_staff=True), kid, tpl).status_code == 403


def test_requester_cannot_approve_own_request(org_a, make_client, kid, tpl):
    teacher = make_client(org_a, 'school_staff')
    req = CertificateRequest.objects.create(student=kid, template=tpl, purpose='x',
                                           requested_by=teacher.user)
    r = teacher.post(f'/certificates/requests/{req.id}/approve/', {}, format='json')
    assert r.status_code == 403
    req.refresh_from_db()
    assert req.status == 'pending'
    admin = make_client(org_a, 'school_admin')
    r = admin.post(f'/certificates/requests/{req.id}/approve/', {}, format='json')
    assert r.status_code == 200, r.content
    req.refresh_from_db()
    assert req.status == 'issued' and req.certificate_id


def test_parent_cannot_approve_even_own_request(org_a, make_client, kid, tpl):
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, kid)
    r = parent.post('/certificates/requests/', {'student': str(kid.id), 'template': str(tpl.id), 'purpose': 'p'}, format='json')
    assert r.status_code == 201, r.content
    rid = r.json()['id'] if 'id' in r.json() else CertificateRequest.objects.get().id
    assert parent.post(f'/certificates/requests/{rid}/approve/', {}, format='json').status_code == 403
    assert parent.post(f'/certificates/requests/{rid}/reject/', {}, format='json').status_code == 403


def test_approve_without_issue_now(org_a, make_client, kid, tpl):
    parent = make_client(org_a, 'parent')
    req = CertificateRequest.objects.create(student=kid, template=tpl, purpose='x', requested_by=parent.user)
    admin = make_client(org_a, 'school_admin')
    r = admin.post(f'/certificates/requests/{req.id}/approve/', {'issue_now': False}, format='json')
    assert r.status_code == 200
    req.refresh_from_db()
    assert req.status == 'approved'


def test_parent_requests_only_for_own_child(org_a, org_b, make_client, kid, tpl):
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, kid)
    other = make_kid(org_a)
    foreign = make_kid(org_b)
    body = lambda s, t: {'student': str(s.id), 'template': str(t.id), 'purpose': 'p'}
    assert parent.post('/certificates/requests/', body(kid, tpl), format='json').status_code == 201
    assert parent.post('/certificates/requests/', body(other, tpl), format='json').status_code == 400
    assert parent.post('/certificates/requests/', body(foreign, tpl), format='json').status_code == 400
    admin_b_tpl = make_template(org_b)
    assert parent.post('/certificates/requests/', body(kid, admin_b_tpl), format='json').status_code == 400


def test_download_ownership(org_a, make_client, kid, tpl):
    admin = make_client(org_a, 'school_admin')
    cert = create_certificate(kid, tpl, admin.user)
    parent = make_client(org_a, 'parent')
    assert parent.get(f'/certificates/certificates/{cert.id}/download/').status_code == 404
    link_parent(org_a, parent.profile, kid)
    r = parent.get(f'/certificates/certificates/{cert.id}/download/')
    assert r.status_code == 200 and r['Content-Type'] == 'application/pdf'
    other_parent = make_client(org_a, 'parent')
    assert other_parent.get(f'/certificates/certificates/{cert.id}/download/').status_code == 404
    assert results(other_parent.get('/certificates/certificates/')) == []
    assert len(results(parent.get('/certificates/certificates/'))) == 1
    assert admin.get(f'/certificates/certificates/{cert.id}/download/').status_code == 200


def test_cross_tenant_certificates(org_a, org_b, make_client, kid, tpl):
    admin_a = make_client(org_a, 'school_admin')
    cert = create_certificate(kid, tpl, admin_a.user)
    admin_b = make_client(org_b, 'school_admin')
    assert results(admin_b.get('/certificates/certificates/')) == []
    assert admin_b.get(f'/certificates/certificates/{cert.id}/').status_code == 404
    assert admin_b.get(f'/certificates/certificates/{cert.id}/download/').status_code == 404
    assert admin_b.get(f'/certificates/certificates/{cert.id}/verification_logs/').status_code == 404
    assert admin_b.post(f'/certificates/certificates/{cert.id}/revoke/', {'reason': 'x'}, format='json').status_code == 404
    assert results(admin_b.get('/certificates/templates/')) == []
    assert admin_b.get('/certificates/certificates/stats/').json()['total_issued'] == 0
    # B cannot issue A's student/template
    assert issue(admin_b, kid, tpl).status_code == 404


def test_verification_logs_staff_only(org_a, make_client, kid, tpl):
    admin = make_client(org_a, 'school_admin')
    cert = create_certificate(kid, tpl, admin.user)
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, kid)
    assert parent.get(f'/certificates/certificates/{cert.id}/verification_logs/').status_code == 403
    assert admin.get(f'/certificates/certificates/{cert.id}/verification_logs/').status_code == 200


def test_template_write_admin_only_and_per_school_type(org_a, org_b, make_client):
    body = {'name': 'B', 'certificate_type': 'bonafide', 'body_template': 'x'}
    assert make_client(org_a, 'parent').post('/certificates/templates/', body, format='json').status_code == 403
    assert make_client(org_a, 'school_staff', is_staff=True).post('/certificates/templates/', body, format='json').status_code == 403
    assert make_client(org_a, 'school_admin').post('/certificates/templates/', body, format='json').status_code == 201
    assert make_client(org_b, 'school_admin').post('/certificates/templates/', body, format='json').status_code == 201
    assert make_client(org_a, 'school_admin').post('/certificates/templates/', body, format='json').status_code == 400


@pytest.mark.parametrize('fmt', ['{prefix}{bogus}', '{prefix}{year}', '{0}{seq}', '{prefix}{seq'])
def test_invalid_number_format_rejected(org_a, make_client, fmt):
    r = make_client(org_a, 'school_admin').post('/certificates/templates/', {
        'name': 'B', 'certificate_type': 'bonafide', 'body_template': 'x', 'number_format': fmt}, format='json')
    assert r.status_code == 400


def test_custom_number_format_sequence_continues(org_a, make_client, kid, tpl):
    tpl.number_format = '{prefix}{year}-{seq:03d}'
    tpl.save()
    admin = make_client(org_a, 'school_admin')
    a = create_certificate(kid, tpl, admin.user)
    b = create_certificate(kid, tpl, admin.user)
    c = create_certificate(kid, tpl, admin.user)
    assert [x.certificate_number[-3:] for x in (a, b, c)] == ['001', '002', '003']
    tpl.number_format = '{seq}/{prefix}'
    tpl.save()
    assert generate_certificate_number(tpl).endswith('/BON-')


def test_same_number_allowed_in_two_schools(org_a, org_b, make_client):
    ka, kb = make_kid(org_a), make_kid(org_b)
    a = create_certificate(ka, make_template(org_a), make_client(org_a, 'school_admin').user)
    b = create_certificate(kb, make_template(org_b), make_client(org_b, 'school_admin').user)
    assert a.certificate_number == b.certificate_number


def test_public_verify_and_expired_reason(anon_client, org_a, make_client, kid, tpl):
    admin = make_client(org_a, 'school_admin')
    cert = create_certificate(kid, tpl, admin.user)
    r = anon_client.get(f'/certificates/verify/{cert.verification_code}/')
    assert r.status_code == 200 and r.json()['is_valid'] is True
    Certificate.objects.filter(pk=cert.pk).update(valid_until=date.today() - timedelta(days=1))
    r = anon_client.get(f'/certificates/verify/{cert.verification_code}/')
    assert r.json()['is_valid'] is False and r.json()['is_expired'] is True
    assert CertificateVerificationLog.objects.latest('verified_at').failure_reason == 'Expired'
    assert anon_client.get('/certificates/verify/nope/').status_code == 404
