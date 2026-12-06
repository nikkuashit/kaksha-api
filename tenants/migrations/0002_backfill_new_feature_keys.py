"""Plans created before `workflows`, `timetable` and `reports` became feature keys
have no entry for them, and a missing key means "off". Switch them on for every
existing plan so no school loses a module it already had."""
from django.db import migrations

NEW_KEYS = ('workflows', 'timetable', 'reports')


def backfill(apps, schema_editor):
    SubscriptionPlan = apps.get_model('tenants', 'SubscriptionPlan')
    for plan in SubscriptionPlan.objects.all():
        features = dict(plan.features or {})
        changed = False
        for key in NEW_KEYS:
            if key not in features:
                features[key] = True
                changed = True
        if changed:
            plan.features = features
            plan.save(update_fields=['features'])


class Migration(migrations.Migration):

    dependencies = [
        ('tenants', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
