"""
Backfill organization FK for all existing UserProfile rows into the
default Organization (super_admin profiles are left null - they're
platform-level, not tied to a single school).
"""
from django.db import migrations


def backfill_organization(apps, schema_editor):
    Organization = apps.get_model('tenants', 'Organization')
    UserProfile = apps.get_model('accounts', 'UserProfile')

    org = Organization.objects.filter(slug='st-vincent-pallotti').first()
    if org is None:
        org, _ = Organization.objects.get_or_create(
            slug='default-organization',
            defaults={'name': 'Default Organization', 'email': 'admin@example.com'},
        )

    UserProfile.objects.filter(
        organization__isnull=True
    ).exclude(role='super_admin').update(organization=org)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0003_userprofile_organization'),
        ('tenants', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(backfill_organization, noop_reverse),
    ]
