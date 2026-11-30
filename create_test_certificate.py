#!/usr/bin/env python
"""
Create Test Certificate for QR Verification

This script creates a test certificate with QR code for verification testing.
Run: pipenv run python create_test_certificate.py
"""

import os
import django
import sys

# Setup Django environment
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')
django.setup()

from django.contrib.auth.models import User
from django.utils import timezone
from student_certificates.models import (
    CertificateTemplate,
    Certificate,
    create_certificate
)
from academics.models import Student, AcademicYear, Grade, Section
from tenants.models import Organization, School


def create_test_data():
    """Create test certificate with QR code"""
    print("Creating test certificate data...")

    # Get or create organization
    org, created = Organization.objects.get_or_create(
        name="Test School System",
        defaults={
            'slug': 'test-school',
            'email': 'admin@testschool.com'
        }
    )
    if created:
        print(f"✓ Created organization: {org.name}")
    else:
        print(f"✓ Using existing organization: {org.name}")

    # Get or create school
    school, created = School.objects.get_or_create(
        organization=org,
        name="Test School",
        defaults={
            'short_name': 'TS',
            'email': 'school@testschool.com',
            'phone': '1234567890'
        }
    )
    if created:
        print(f"✓ Created school: {school.name}")
    else:
        print(f"✓ Using existing school: {school.name}")

    # Get or create admin user
    user, created = User.objects.get_or_create(
        username='admin',
        defaults={
            'email': 'admin@testschool.com',
            'is_staff': True,
            'is_superuser': True
        }
    )
    if created:
        user.set_password('admin123')
        user.save()
        print(f"✓ Created admin user (username: admin, password: admin123)")
    else:
        print(f"✓ Using existing admin user: {user.username}")

    # Get or create academic year
    academic_year, created = AcademicYear.objects.get_or_create(
        name="2024-2025",
        defaults={
            'start_date': timezone.now().date(),
            'end_date': timezone.now().date().replace(year=timezone.now().year + 1),
            'is_current': True
        }
    )
    if created:
        print(f"✓ Created academic year: {academic_year.name}")
    else:
        print(f"✓ Using existing academic year: {academic_year.name}")

    # Get or create grade
    grade, created = Grade.objects.get_or_create(
        organization=org,
        school=school,
        name="Grade 10",
        defaults={
            'short_name': '10',
            'display_order': 10
        }
    )
    if created:
        print(f"✓ Created grade: {grade.name}")
    else:
        print(f"✓ Using existing grade: {grade.name}")

    # Get or create section
    section, created = Section.objects.get_or_create(
        organization=org,
        school=school,
        grade=grade,
        name="Section A",
        defaults={
            'capacity': 40
        }
    )
    if created:
        print(f"✓ Created section: {section.name}")
    else:
        print(f"✓ Using existing section: {section.name}")

    # Get or create student
    student, created = Student.objects.get_or_create(
        organization=org,
        school=school,
        admission_number="TEST001",
        defaults={
            'first_name': 'John',
            'last_name': 'Doe',
            'date_of_birth': timezone.now().date().replace(year=timezone.now().year - 15),
            'gender': 'male',
            'current_class': section,
            'father_name': 'Robert Doe',
            'mother_name': 'Jane Doe',
            'address': '123 Test Street, Test City',
            'status': 'active'
        }
    )
    if created:
        print(f"✓ Created student: {student.first_name} {student.last_name}")
    else:
        print(f"✓ Using existing student: {student.first_name} {student.last_name}")

    # Get or create certificate template
    template, created = CertificateTemplate.objects.get_or_create(
        certificate_type='bonafide',
        defaults={
            'name': 'Bonafide Certificate',
            'header_text': 'This is to certify that',
            'body_template': '''{{student_name}} is a bonafide student of this school studying in {{class}} {{section}}.

The student bears good moral character and conduct.

This certificate is issued on request.''',
            'footer_text': 'Principal',
            'number_prefix': 'BON-',
            'number_format': '{prefix}{year}/{seq:05d}',
            'include_qr_code': True,
            'include_school_logo': True,
            'include_school_seal': True,
            'is_active': True,
            'created_by': user
        }
    )
    if created:
        print(f"✓ Created certificate template: {template.name}")
    else:
        print(f"✓ Using existing certificate template: {template.name}")

    # Create certificate
    certificate = create_certificate(
        student=student,
        template=template,
        issued_by=user,
        additional_data={
            'purpose': 'Testing QR verification system'
        }
    )
    print(f"\n✓ Created certificate: {certificate.certificate_number}")
    print(f"✓ Verification Code: {certificate.verification_code}")
    print(f"✓ Verification URL: {certificate.get_verification_url()}")
    print(f"\n✓ QR Code (Base64): {certificate.qr_code_image[:50]}...")

    print("\n" + "="*80)
    print("TEST CERTIFICATE CREATED SUCCESSFULLY!")
    print("="*80)
    print(f"\nCertificate Number: {certificate.certificate_number}")
    print(f"Verification Code: {certificate.verification_code}")
    print(f"Verification URL: {certificate.get_verification_url()}")
    print(f"\nYou can test verification at:")
    print(f"  - GET  http://localhost:8000/certificates/verify/{certificate.verification_code}/")
    print(f"  - POST http://localhost:8000/certificates/verify/")
    print(f"         (with body: {{'verification_code': '{certificate.verification_code}'}})")
    print("\nFrontend verification page:")
    print(f"  http://localhost:5173/verify")
    print("="*80)

    return certificate


if __name__ == '__main__':
    try:
        certificate = create_test_data()
        sys.exit(0)
    except Exception as e:
        print(f"\n✗ Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
