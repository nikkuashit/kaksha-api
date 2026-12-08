"""
Data migration: create the default fee heads for every school that has fee
types and point every existing FeeStructure at the head matching its fee
type (by name/code keywords; otherwise a custom head named after the type).
Nothing is deleted or re-priced; the fee_type column stays the source of truth
for old clients. Reversible (clears fee_head, removes heads it created).
"""
from django.db import migrations

DEFAULTS = {
    'tuition': ('Tuition', 'TUI'), 'admission': ('Admission', 'ADM'), 'exam': ('Exam', 'EXM'),
    'transport': ('Transport', 'TRN'), 'uniform': ('Uniform', 'UNI'),
}
KEYWORDS = {
    'tuition': ('tuition', 'tution', 'school fee', 'academic'),
    'admission': ('admission', 'registration', 'enrol'),
    'exam': ('exam', 'test'),
    'transport': ('transport', 'bus', 'van'),
    'uniform': ('uniform', 'dress', 'kit'),
}


def kind_of(fee_type):
    text = f"{fee_type.name} {fee_type.code}".lower()
    for kind, words in KEYWORDS.items():
        if any(w in text for w in words):
            return kind
    return 'custom'


def forwards(apps, schema_editor):
    FeeType = apps.get_model('fees', 'FeeType')
    FeeStructure = apps.get_model('fees', 'FeeStructure')
    FeeHead = apps.get_model('fees', 'FeeHead')
    org_ids = set(FeeType.objects.values_list('organization_id', flat=True))
    for org_id in org_ids:
        if org_id is None:
            continue
        for kind, (name, code) in DEFAULTS.items():
            FeeHead.objects.get_or_create(
                organization_id=org_id, code=code, defaults={'name': name, 'kind': kind})
    for ft in FeeType.objects.exclude(organization_id=None):
        kind = kind_of(ft)
        if kind == 'custom':
            code = (ft.code or ft.name)[:20].upper()
            head, _ = FeeHead.objects.get_or_create(
                organization_id=ft.organization_id, code=code,
                defaults={'name': ft.name[:100], 'kind': 'custom'})
        else:
            name, code = DEFAULTS[kind]
            head = FeeHead.objects.get(organization_id=ft.organization_id, code=code)
        FeeStructure.objects.filter(fee_type=ft, fee_head__isnull=True).update(fee_head=head)


def backwards(apps, schema_editor):
    apps.get_model('fees', 'FeeStructure').objects.update(fee_head=None)
    apps.get_model('fees', 'FeeHead').objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [('fees', '0007_fee_heads_receipt_template')]
    operations = [migrations.RunPython(forwards, backwards)]
