"""
Helpers for data migrations that give existing rows an organization.

Convention (same as academics.0019 / accounts.0004): existing rows belong to
the ONE organization if exactly one exists, otherwise to the original pilot
school (slug 'st-vincent-pallotti') if it exists, otherwise they are left
NULL for an operator to assign. Rows left NULL are invisible to every school
(scoping fails closed), never leaked.

Usage in a migration:

    from tenants.migration_utils import backfill_organization

    def forwards(apps, schema_editor):
        backfill_organization(apps, ['fees.FeeType', 'fees.FeeStructure'])

    operations = [..., migrations.RunPython(forwards, migrations.RunPython.noop)]
"""
PILOT_SLUG = 'st-vincent-pallotti'


def default_organization(apps):
    Organization = apps.get_model('tenants', 'Organization')
    orgs = list(Organization.objects.all()[:2])
    if len(orgs) == 1:
        return orgs[0]
    return Organization.objects.filter(slug=PILOT_SLUG).first()


def backfill_organization(apps, model_labels, field='organization'):
    organization = default_organization(apps)
    if organization is None:
        return 0
    updated = 0
    for label in model_labels:
        app_label, model_name = label.split('.')
        model = apps.get_model(app_label, model_name)
        updated += model._base_manager.filter(**{f'{field}__isnull': True}).update(**{field: organization})
    return updated
