"""
Management command to seed default certificate templates
"""

from tenants.audit import suspend_audit
from django.core.management.base import BaseCommand
from student_certificates.models import CertificateTemplate


class Command(BaseCommand):
    help = 'Seed default certificate templates'

    def add_arguments(self, parser):
        parser.add_argument('--org', help='Organization slug (default: every organization)')

    @suspend_audit
    def handle(self, *args, **kwargs):
        from tenants.models import Organization
        orgs = Organization.objects.all()
        if kwargs.get('org'):
            orgs = orgs.filter(slug=kwargs['org'])
        for org in orgs:
            self.stdout.write(f"Seeding templates for {org.slug}")
            self.seed(org)

    def seed(self, org):
        templates = [
            {
                'name': 'Transfer Certificate',
                'certificate_type': 'transfer',
                'number_prefix': 'TC-',
                'header_text': 'This is to certify that',
                'body_template': '''
                    <p>{{student_name}}, son/daughter of {{father_name}} and {{mother_name}},
                    was a bonafide student of {{school_name}} from the academic year _____ to _____.</p>

                    <p>The student was enrolled in {{class}} and has completed the course of study
                    prescribed for the grade. His/Her conduct and character during the period of
                    study have been satisfactory.</p>

                    <p>Date of Birth: {{date_of_birth}}</p>
                    <p>Admission Number: {{admission_number}}</p>
                    <p>Date of Leaving: {{issued_date}}</p>

                    <p>This certificate is issued as per the request of the student/parent.</p>
                ''',
                'footer_text': 'This is a computer-generated certificate and does not require a signature.',
                'signature_lines': [
                    {'title': 'Class Teacher', 'name': '__________________'},
                    {'title': 'Principal', 'name': '__________________'}
                ],
                'include_qr_code': True,
                'include_school_logo': True,
                'include_school_seal': True,
                'validity_days': None,
            },
            {
                'name': 'Bonafide Certificate',
                'certificate_type': 'bonafide',
                'number_prefix': 'BON-',
                'header_text': 'BONAFIDE CERTIFICATE',
                'body_template': '''
                    <p>This is to certify that {{student_name}}, son/daughter of {{father_name}}
                    and {{mother_name}}, is a bonafide student of {{school_name}} for the academic
                    year {{academic_year}}.</p>

                    <p>Student Details:</p>
                    <ul>
                        <li>Admission Number: {{admission_number}}</li>
                        <li>Date of Birth: {{date_of_birth}}</li>
                        <li>Class: {{class}}</li>
                        <li>Gender: {{gender}}</li>
                    </ul>

                    <p>This certificate is issued for the purpose of: <strong>[To be filled]</strong></p>
                ''',
                'footer_text': 'This certificate is valid for 6 months from the date of issue.',
                'signature_lines': [
                    {'title': 'Principal', 'name': '__________________'}
                ],
                'include_qr_code': True,
                'include_school_logo': True,
                'include_school_seal': True,
                'validity_days': 180,
            },
            {
                'name': 'Character Certificate',
                'certificate_type': 'character',
                'number_prefix': 'CHAR-',
                'header_text': 'CHARACTER CERTIFICATE',
                'body_template': '''
                    <p>This is to certify that {{student_name}}, son/daughter of {{father_name}}
                    and {{mother_name}}, was a student of {{school_name}} from _____ to _____.</p>

                    <p>During the period of study, the student has maintained good moral character
                    and discipline. His/Her behavior and conduct have been exemplary throughout
                    his/her association with this institution.</p>

                    <p>Student Details:</p>
                    <ul>
                        <li>Admission Number: {{admission_number}}</li>
                        <li>Date of Birth: {{date_of_birth}}</li>
                        <li>Class: {{class}}</li>
                    </ul>

                    <p>We wish him/her success in all future endeavors.</p>
                ''',
                'footer_text': 'This certificate is issued as per the request of the student/parent.',
                'signature_lines': [
                    {'title': 'Class Teacher', 'name': '__________________'},
                    {'title': 'Principal', 'name': '__________________'}
                ],
                'include_qr_code': True,
                'include_school_logo': True,
                'include_school_seal': True,
                'validity_days': None,
            },
        ]

        created_count = 0
        updated_count = 0

        for template_data in templates:
            template, created = CertificateTemplate.all_objects.update_or_create(
                organization=org,
                certificate_type=template_data['certificate_type'],
                defaults=template_data
            )

            if created:
                created_count += 1
                self.stdout.write(
                    self.style.SUCCESS(f"Created template: {template.name}")
                )
            else:
                updated_count += 1
                self.stdout.write(
                    self.style.WARNING(f"Updated template: {template.name}")
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"\nSeeding complete: {created_count} created, {updated_count} updated"
            )
        )
