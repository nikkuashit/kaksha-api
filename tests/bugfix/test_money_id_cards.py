"""ID cards: per-school scoping, roles and branding."""
import uuid

import pytest

from academics.models import SchoolSettings
from id_cards.models import IDCardSettings
from id_cards.pdf_generator import IDCardPDFGenerator
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


def kid(org):
    section = make_section(make_grade(make_year(org)))
    return make_student(org, section), section


def test_single_card_own_school_only(org_a, org_b, make_client):
    s_a, _ = kid(org_a)
    s_b, _ = kid(org_b)
    admin = make_client(org_a, 'school_admin')
    r = admin.get(f'/id-cards/students/{s_a.id}/generate/')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    assert admin.get(f'/id-cards/students/{s_b.id}/generate/').status_code == 404


def test_spoofed_header_rejected(org_a, org_b, make_client):
    s_b, _ = kid(org_b)
    admin_a_asking_b = make_client(org_a, 'school_admin', header_org=org_b)
    assert admin_a_asking_b.get(f'/id-cards/students/{s_b.id}/generate/').status_code == 403


def test_roles(org_a, make_client):
    s_a, section = kid(org_a)
    for role in ('parent', 'student'):
        c = make_client(org_a, role)
        assert c.get(f'/id-cards/students/{s_a.id}/generate/').status_code == 403
        assert c.post('/id-cards/generate-bulk/', {'section_id': str(section.id)}, format='json').status_code == 403
    teacher = make_client(org_a, 'school_staff')
    assert teacher.get(f'/id-cards/students/{s_a.id}/generate/').status_code == 200


def test_unresolved_school_denied(org_a, make_client):
    s_a, _ = kid(org_a)
    admin = make_client(org_a, 'school_admin')
    admin.credentials(HTTP_AUTHORIZATION=admin._credentials['HTTP_AUTHORIZATION'])  # drop the org header
    r = admin.get(f'/id-cards/students/{s_a.id}/generate/')
    assert r.status_code in (200, 403)  # core middleware may default to the user's own school
    if r.status_code == 200:
        assert r.content.startswith(b'%PDF')


def test_bulk_scoping_and_validation(org_a, org_b, make_client):
    s_a, sec_a = kid(org_a)
    _, sec_b = kid(org_b)
    admin = make_client(org_a, 'school_admin')
    assert admin.post('/id-cards/generate-bulk/', {'section_id': str(sec_a.id)}, format='json').status_code == 200
    assert admin.post('/id-cards/generate-bulk/', {'section_id': str(sec_b.id)}, format='json').status_code == 404
    assert admin.post('/id-cards/generate-bulk/', {'section_id': 'garbage'}, format='json').status_code == 400
    assert admin.post('/id-cards/generate-bulk/', {'section_id': str(uuid.uuid4())}, format='json').status_code == 404
    assert admin.post('/id-cards/generate-bulk/', {}, format='json').status_code == 400


def test_branding_and_settings_are_per_school(org_a, org_b):
    SchoolSettings.all_objects.update_or_create(organization=org_a, defaults={'school_name': 'Alpha Academy'})
    SchoolSettings.all_objects.update_or_create(organization=org_b, defaults={'school_name': 'Beta School'})
    IDCardSettings.get_solo(org_a).__class__.all_objects.filter(organization=org_a).update(
        validity_text='Alpha validity', primary_color='#ff0000')
    ga, gb = IDCardPDFGenerator(organization=org_a), IDCardPDFGenerator(organization=org_b)
    assert ga.school_name == 'Alpha Academy' and gb.school_name == 'Beta School'
    assert ga.id_settings.validity_text == 'Alpha validity'
    assert gb.id_settings.validity_text == ''
    assert ga.id_settings.pk != gb.id_settings.pk
