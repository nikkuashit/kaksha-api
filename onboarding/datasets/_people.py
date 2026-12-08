"""Helpers shared by the students and parents datasets (not a dataset). Reuses academics.student_import."""
import re

from django.utils import timezone

from academics import student_import as si
from academics.models import Student

_FLOATISH = re.compile(r'^(\d+)\.0+$')
_FORMULA = re.compile(r'^[=@]+')
CREDENTIALS_EXTRA = 'credentials'


def clean_number_text(text):
    """'1001.0' -> '1001' (a number that went through a spreadsheet float). Leading zeros are kept: '007' stays '007'."""
    text = (text or '').strip()
    m = _FLOATISH.match(text)
    return m.group(1) if m else text


def normalise_raw(row, columns=('admission_number',), number_columns=()):
    """Same cleaning the engine does later (leading =/@) plus float-looking identifiers, in place on row.raw."""
    for col in columns:
        text = _FORMULA.sub('', row.raw.get(col, '') or '').strip()
        row.raw[col] = clean_number_text(text) if col in number_columns else text


def adm_key(text):
    return clean_number_text(text).lower()


def parent_index(ctx):
    """This school's parents by phone/e-mail, built once per request and kept up to date by the datasets that
    create parents (stored on the context, NOT in ctx.memo: apply_row must not lose it between rows)."""
    index = getattr(ctx, '_people_parent_index', None)
    if index is None:
        index = ctx._people_parent_index = si._ParentIndex(ctx.organization)
    return index


def student_by_admission(ctx, admission_number):
    return (Student.all_objects.filter(organization=ctx.organization, deleted_at__isnull=True,
                                       admission_number__iexact=clean_number_text(admission_number))
            .select_related('current_section__grade').first())


def students_by_admission(ctx, admissions):
    keys = {adm_key(a) for a in admissions if a}
    if not keys:
        return {}
    from django.db.models.functions import Lower
    return {s.adm_lower: s for s in (Student.all_objects.filter(organization=ctx.organization, deleted_at__isnull=True)
                                     .annotate(adm_lower=Lower('admission_number')).filter(adm_lower__in=keys)
                                     .select_related('current_section__grade'))}


def credentials_filename():
    return f'parent-logins-{timezone.localtime().strftime("%Y%m%d-%H%M")}.csv'


def declare_credentials(ctx):
    """Make the commit response carry the credentials file (with its header) even if this chunk made no logins."""
    if ctx.mode == 'commit':
        ctx.add_extra(CREDENTIALS_EXTRA, credentials_filename(), si.CREDENTIAL_HEADERS)


def add_credentials(ctx, cred):
    if cred:
        ctx.add_extra(CREDENTIALS_EXTRA, credentials_filename(), si.CREDENTIAL_HEADERS, [cred])
