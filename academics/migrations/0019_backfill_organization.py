"""
Backfill organization FK for all existing academics rows into the
pre-existing default Organization (created by seed_erp_data.py /
tenants app). The FK stays nullable going forward (matches
UserProfile.organization) - existing test factories predate
multi-tenancy and don't set it; application code (ViewSets, via
TenantScopedViewSetMixin.perform_create) always sets it for new rows
created through the API.
"""
from django.db import migrations


def backfill_organization(apps, schema_editor):
    Organization = apps.get_model('tenants', 'Organization')
    org = Organization.objects.filter(slug='st-vincent-pallotti').first()
    if org is None:
        # No pre-existing tenant (e.g. a fresh install/test DB with no seed
        # data run yet) - get_or_create a placeholder default org so the
        # backfill has somewhere to point existing rows. get_or_create (not
        # create) because accounts' own backfill migration may have already
        # created this same row.
        org, _ = Organization.objects.get_or_create(
            slug='default-organization',
            defaults={'name': 'Default Organization', 'email': 'admin@example.com'},
        )

    model_names = [
        'AcademicYear', 'ExamType', 'GradeType', 'GradingScale',
        'Parent', 'RoomLayout', 'SchoolSettings', 'Student', 'Subject',
    ]
    for model_name in model_names:
        Model = apps.get_model('academics', model_name)
        Model.objects.filter(organization__isnull=True).update(organization=org)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('academics', '0018_academicyear_organization_examtype_organization_and_more'),
        ('tenants', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(backfill_organization, noop_reverse),
    ]
