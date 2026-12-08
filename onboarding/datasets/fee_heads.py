"""Fee heads and the school's receipt template, on ONE sheet.

``row_type`` says what a row is:

* ``head``              -> FeeHead (natural key: code, unique per school)
* ``receipt_template``  -> the school's single ReceiptTemplate (header, footer, terms, prefix, signatory).
                           The logo is an upload and is not imported. At most one such row per file.

Blank cells keep existing values. Nothing is ever deleted.
"""
import re
from decimal import Decimal

from fees.models_heads import FeeHead, ReceiptTemplate

from ..registry import Column, Dataset, register

KINDS = tuple(k for k, _ in FeeHead.KIND_CHOICES)
Q = Decimal('0.01')


def _series(text):
    return (text or '').strip().upper()


class FeeHeadsDataset(Dataset):
    key = 'fee_heads'
    label = 'Fee heads and receipt'
    description = ('Fee heads (Tuition, Transport...) with GST and receipt series, plus the look of the fee receipt '
                   '(header, footer, terms, prefix, signatory).')
    feeds = 'Fee structures, receipts, fee collection reports'
    sheet_name = 'Fee Heads'
    order = 70
    natural_key = ('row_type', 'code')
    module_link = '/admin/fees/heads'
    columns = (
        Column('row_type', 'Row type', type='choice', choices=('head', 'receipt_template'), example='head',
               choice_aliases={'fee_head': 'head', 'fee head': 'head', 'receipt': 'receipt_template',
                               'receipt template': 'receipt_template'},
               help='head = a fee head (default when blank); receipt_template = the receipt look (only one row).'),
        Column('code', 'Head code', max_length=20, example='EXAMPLE-TUI', aliases=('fee_head_code',),
               help='Heads only. Short unique code, for example TUI. The same code updates that head.'),
        Column('name', 'Head name', max_length=100, example='Tuition', aliases=('fee_head', 'fee_head_name'),
               help='Heads only. Name of the fee head (required for a new head).'),
        Column('kind', 'Kind', type='choice', choices=KINDS, example='tuition', aliases=('head_kind',),
               choice_aliases={'tution': 'tuition', 'other': 'custom'},
               help='Heads only. One of: ' + ', '.join(KINDS) + '. Blank = custom for new heads.'),
        Column('gst_percent', 'GST %', type='decimal', min_value=0, max_value=100, example='0', aliases=('gst', 'tax_percent'),
               help='Heads only. GST included in the amount, 0-100 (0 = not taxable; most school fees are exempt).'),
        Column('is_refundable', 'Refundable', type='bool', example='No', help='Heads only. Yes if the fee is refundable (deposits).'),
        Column('receipt_series', 'Receipt series', max_length=10, example='', aliases=('series',),
               help='Heads only. Optional receipt number prefix for this head (letters and digits).'),
        Column('description', 'Description', example='', help='Heads only. Optional note.'),
        Column('is_active', 'Active', type='bool', example='Yes', help='Heads only. Blank keeps the existing value (new = Yes).'),
        Column('numbering_prefix', 'Receipt number prefix', max_length=10, example='', aliases=('receipt_prefix',),
               help='Receipt template row only. Receipt number prefix of the school (letters and digits, default RCP).'),
        Column('header_text', 'Receipt header text', example='', help='Receipt template row only. Lines under the school name (address, affiliation no., phone).'),
        Column('footer_text', 'Receipt footer text', example='', help='Receipt template row only.'),
        Column('terms', 'Receipt terms', example='', aliases=('terms_and_conditions',), help='Receipt template row only. Terms printed at the bottom.'),
        Column('show_head_breakdown', 'Show head breakdown', type='bool', example='', help='Receipt template row only. Yes to list amounts per fee head.'),
        Column('signatory_name', 'Signatory name', max_length=100, example='', help='Receipt template row only.'),
        Column('signatory_title', 'Signatory title', max_length=100, example='', help='Receipt template row only, for example Accountant.'),
    )

    # ------------------------------------------------------------------ contract helpers
    def existing_count(self, organization):
        return FeeHead.all_objects.filter(organization=organization).count()

    def lookup_values(self, organization):
        return {}

    def _type(self, row):
        return row.values.get('row_type') or 'head'

    def natural_key_of(self, ctx, row):
        if self._type(row) == 'receipt_template':
            return ('receipt_template', '')
        code = (row.values.get('code') or '').strip().lower()
        return ('head', code) if code else None

    def _head(self, ctx, row):
        return FeeHead.all_objects.filter(organization=ctx.organization, code__iexact=row.values['code'].strip()).first()

    def _template(self, ctx):
        return ReceiptTemplate.all_objects.filter(organization=ctx.organization).first()

    # ------------------------------------------------------------------ validation
    def validate_row(self, ctx, row):
        v = row.values
        if self._type(row) == 'receipt_template':
            if any(v.get(c) for c in ('code', 'name', 'kind', 'gst_percent', 'receipt_series')):
                row.warn('row_type', 'Head columns are not used on the receipt template row and were ignored.')
            prefix = _series(v.get('numbering_prefix'))
            if prefix and not prefix.replace('_', '').isalnum():
                row.error('numbering_prefix', 'Use letters and digits only (max 10).')
            return
        if not v.get('code'):
            row.error('code', 'Head code is required.')
            return
        row.scratch['code'] = v['code'].strip().upper()
        existing = self._head(ctx, row)
        if existing is None and not v.get('name'):
            row.error('name', 'Head name is required for a new fee head.')
        series = _series(v.get('receipt_series'))
        if series and not series.replace('_', '').isalnum():
            row.error('receipt_series', 'Use letters and digits only.')

    # ------------------------------------------------------------------ fields
    def _head_fields(self, row):
        v = row.values
        fields = {}
        for c in ('name', 'kind', 'is_refundable', 'description', 'is_active'):
            if v.get(c) is not None:
                fields[c] = v[c]
        if v.get('gst_percent') is not None:
            fields['gst_percent'] = Decimal(v['gst_percent']).quantize(Q)
        if v.get('receipt_series') is not None:
            fields['receipt_series'] = _series(v['receipt_series'])
        return fields

    def _template_fields(self, row):
        v = row.values
        fields = {c: v[c] for c in ('header_text', 'footer_text', 'terms', 'show_head_breakdown',
                                    'signatory_name', 'signatory_title') if v.get(c) is not None}
        if v.get('numbering_prefix'):
            fields['numbering_prefix'] = _series(v['numbering_prefix'])
        return fields

    # ------------------------------------------------------------------ plan / apply
    def plan_row(self, ctx, row):
        if self._type(row) == 'receipt_template':
            obj, fields = self._template(ctx), self._template_fields(row)
        else:
            obj, fields = self._head(ctx, row), self._head_fields(row)
        if obj is None:
            return 'create'
        return 'update' if any(getattr(obj, k) != val for k, val in fields.items()) else 'unchanged'

    def apply_row(self, ctx, row):
        if self._type(row) == 'receipt_template':
            obj, fields = self._template(ctx), self._template_fields(row)
            if obj is None:
                ReceiptTemplate.all_objects.create(organization=ctx.organization, **fields)
                return 'created'
        else:
            obj, fields = self._head(ctx, row), self._head_fields(row)
            if obj is None:
                FeeHead.all_objects.create(organization=ctx.organization, code=row.scratch['code'],
                                           **{'kind': 'custom', **fields})
                return 'created'
        changed = {k: val for k, val in fields.items() if getattr(obj, k) != val}
        if not changed:
            return 'unchanged'
        for k, val in changed.items():
            setattr(obj, k, val)
        obj.save()
        return 'updated'


register(FeeHeadsDataset())
