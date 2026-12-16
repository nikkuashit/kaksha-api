"""Data for the dynamic pricing engine, chosen so every existing school's quote is unchanged:
  * the PricingConfig singleton at today's rule (Rs 10/student, 18% GST capped at Rs 50);
  * one ModulePrice row per add-on module at price 0 (editable by the platform admin);
  * the notification tiers (none/basic/standard/premium); no school is on one until assigned;
  * the new feature keys (notifications + three channels) switched ON for every plan and every
    school that already had all the previous modules, so nobody loses anything.
Reverse is a no-op for the feature flags (extra keys are harmless) and deletes nothing else."""
from decimal import Decimal

from django.db import migrations

OLD_KEYS = (
    'transport', 'hr', 'library', 'inventory', 'visitors', 'id_cards', 'report_cards',
    'communications', 'certificates', 'workflows', 'timetable', 'reports',
)
NEW_KEYS = ('notifications', 'notify_whatsapp', 'notify_sms', 'notify_voice')

MODULE_LABELS = [
    ('transport', 'Transport'), ('hr', 'HR and payroll'), ('library', 'Library'),
    ('inventory', 'Inventory'), ('visitors', 'Visitors'), ('id_cards', 'ID cards'),
    ('report_cards', 'Report cards'), ('communications', 'Communications'),
    ('certificates', 'Certificates'), ('workflows', 'Workflows'), ('timetable', 'Timetable'),
    ('reports', 'Reports'), ('notifications', 'Notifications'),
]

# key, label, price, whatsapp/sms/voice-minutes included per student, overage rates wa/sms/voice
TIERS = [
    ('none', 'No notifications add-on', '0', '0', '0', '0', '0', '0', '0'),
    ('basic', 'Basic', '2', '1', '1', '0', '0.40', '0.25', '1.50'),
    ('standard', 'Standard', '4', '3', '2', '0.1', '0.35', '0.22', '1.25'),
    ('premium', 'Premium', '8', '6', '4', '0.3', '0.30', '0.20', '1.00'),
]


def forwards(apps, schema_editor):
    PricingConfig = apps.get_model('tenants', 'PricingConfig')
    ModulePrice = apps.get_model('tenants', 'ModulePrice')
    NotificationTier = apps.get_model('tenants', 'NotificationTier')
    SubscriptionPlan = apps.get_model('tenants', 'SubscriptionPlan')
    Subscription = apps.get_model('tenants', 'Subscription')

    PricingConfig.objects.get_or_create(pk=1)
    for order, (key, label) in enumerate(MODULE_LABELS):
        ModulePrice.objects.get_or_create(
            feature_key=key, defaults={'label': label, 'sort_order': order * 10})
    for order, (key, label, price, wa, sms, voice, rwa, rsms, rvoice) in enumerate(TIERS):
        NotificationTier.objects.get_or_create(key=key, defaults={
            'label': label, 'sort_order': order * 10,
            'price_per_student_month': Decimal(price),
            'whatsapp_included_per_student': Decimal(wa),
            'sms_included_per_student': Decimal(sms),
            'voice_minutes_included_per_student': Decimal(voice),
            'whatsapp_overage_rate': Decimal(rwa),
            'sms_overage_rate': Decimal(rsms),
            'voice_overage_rate_per_minute': Decimal(rvoice),
        })

    for plan in SubscriptionPlan.objects.all():
        features = dict(plan.features or {})
        if all(features.get(k) for k in OLD_KEYS):
            changed = False
            for key in NEW_KEYS:
                if key not in features:
                    features[key] = True
                    changed = True
            if changed:
                plan.features = features
                plan.save(update_fields=['features'])

    # A school that has every old module only thanks to its own overrides (plan is partial).
    for sub in Subscription.objects.select_related('plan'):
        overrides = dict(sub.feature_overrides or {})
        plan_features = sub.plan.features or {}
        has_all = all(overrides[k] if k in overrides else plan_features.get(k) for k in OLD_KEYS)
        if not has_all:
            continue
        changed = False
        for key in NEW_KEYS:
            if key not in overrides and not plan_features.get(key):
                overrides[key] = True
                changed = True
        if changed:
            sub.feature_overrides = overrides
            sub.save(update_fields=['feature_overrides'])


class Migration(migrations.Migration):

    dependencies = [
        ('tenants', '0008_dynamic_pricing'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
