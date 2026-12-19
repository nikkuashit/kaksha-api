"""
Subscription invoices (GST), made from the pricing engine's quote.

* Numbered per Indian financial year: KSK/2026-27/0001 (April to March).
* The lines of the quote are FROZEN on the invoice, so a later price change never alters an issued invoice.
* One live invoice per school per month (a cancelled one does not count).
* GST: CGST + SGST halves when the school is in the company's own state, otherwise IGST; with no company state
  set, a single "GST" line.
* A fully paid or cancelled invoice is final.
"""
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from tenants import pricing_engine
from tenants.models import Invoice

PREFIX = 'KSK'


class InvoiceError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def financial_year(day):
    start = day.year if day.month >= 4 else day.year - 1
    return f'{start}-{str(start + 1)[-2:]}'


def next_number(day):
    base = f'{PREFIX}/{financial_year(day)}/'
    last = 0
    for number in Invoice.objects.filter(invoice_number__startswith=base).values_list('invoice_number', flat=True):
        try:
            last = max(last, int(number.rsplit('/', 1)[1]))
        except (ValueError, IndexError):
            continue
    return f'{base}{last + 1:04d}'


def _freeze(lines):
    return [{**l, 'quantity': str(l['quantity']), 'unit_price': None if l['unit_price'] is None else str(l['unit_price']),
             'amount': str(l['amount'])} for l in lines]


def create_invoice(subscription, period=None, due_days=None, notes='', today=None):
    """A pending invoice for ``period`` ('YYYY-MM', default this month). Raises InvoiceError."""
    today = today or timezone.localdate()
    period = period or pricing_engine.current_period(today)
    if not pricing_engine.valid_period(period):
        raise InvoiceError("Use a period like 2026-12.")
    org = subscription.organization
    if Invoice.objects.filter(subscription=subscription, period=period).exclude(status='cancelled').exists():
        raise InvoiceError(f'{org.name} already has an invoice for {period}.', status=409)
    q = pricing_engine.quote(org, period=period)
    if q['total'] <= 0:
        raise InvoiceError('The quote for this month is zero, so there is nothing to invoice.')
    days = settings.INVOICE_DUE_DAYS if due_days is None else int(due_days)
    for _ in range(5):                                   # a concurrent invoice may take the number first
        try:
            with transaction.atomic():
                return Invoice.objects.create(
                    subscription=subscription, invoice_number=next_number(today), amount=q['subtotal'],
                    tax_amount=q['gst_amount'], total_amount=q['total'], status='pending', invoice_date=today,
                    due_date=today + timedelta(days=days), period=period, lines=_freeze(q['lines']),
                    gst_rate=q['gst_rate'], notes=str(notes or '')[:1000])
        except IntegrityError:
            continue
    raise InvoiceError('Could not allocate an invoice number. Please try again.', status=503)


def mark_paid(invoice, method='', transaction_id='', paid_date=None):
    if invoice.status == 'paid':
        raise InvoiceError('This invoice is already paid.', status=409)
    if invoice.status == 'cancelled':
        raise InvoiceError('A cancelled invoice cannot be paid.', status=409)
    invoice.status, invoice.paid_date = 'paid', paid_date or timezone.localdate()
    invoice.payment_method, invoice.transaction_id = str(method or '')[:50], str(transaction_id or '')[:100]
    invoice.save()
    return invoice


def cancel(invoice):
    if invoice.status == 'paid':
        raise InvoiceError('A paid invoice cannot be cancelled.', status=409)
    invoice.status = 'cancelled'
    invoice.save(update_fields=['status', 'updated_at'])
    return invoice


def is_overdue(invoice, today=None):
    return invoice.status in ('pending', 'overdue') and invoice.due_date < (today or timezone.localdate())


def mark_overdue(today=None):
    """Pending invoices past their due date become 'overdue'. Returns how many changed."""
    return Invoice.objects.filter(status='pending', due_date__lt=today or timezone.localdate()).update(status='overdue')


def gst_split(invoice, school_state=''):
    """[(label, amount)] for the tax of an invoice (see the module note)."""
    tax = Decimal(invoice.tax_amount)
    company = (getattr(settings, 'COMPANY_STATE', '') or '').strip().lower()
    if not company:
        return [('GST', tax)]
    if company == (school_state or '').strip().lower():
        half = (tax / 2).quantize(Decimal('0.01'))
        return [('CGST', half), ('SGST', tax - half)]
    return [('IGST', tax)]


def invoice_pdf(invoice):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from kaksha.pdf_text import safe_para, safe_text

    org = invoice.subscription.organization
    styles = getSampleStyleSheet()
    small = ParagraphStyle('small', parent=styles['Normal'], fontSize=8, textColor=colors.grey)
    right = ParagraphStyle('right', parent=styles['Normal'], alignment=2)
    money = lambda v: f'Rs. {Decimal(v):,.2f}'          # noqa: E731
    story = [Paragraph(safe_text(settings.COMPANY_NAME), styles['Title']), Paragraph('TAX INVOICE', styles['Heading3'])]
    seller = [settings.COMPANY_ADDRESS, f'GSTIN: {settings.COMPANY_GSTIN}' if settings.COMPANY_GSTIN else '',
              f'PAN: {settings.COMPANY_PAN}' if settings.COMPANY_PAN else '']
    story += [Paragraph(safe_para('<br/>'.join(x for x in seller if x)), small), Spacer(1, 6 * mm)]
    meta = Table([
        ['Invoice number', invoice.invoice_number, 'Invoice date', invoice.invoice_date.strftime('%d %b %Y')],
        ['Billing period', invoice.period or '', 'Due date', invoice.due_date.strftime('%d %b %Y')],
        ['Status', invoice.status.title(), 'SAC', settings.INVOICE_SAC],
    ], colWidths=[32 * mm, 55 * mm, 28 * mm, 50 * mm])
    meta.setStyle(TableStyle([('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'), ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
                              ('FONTSIZE', (0, 0), (-1, -1), 9), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))
    story += [meta, Spacer(1, 5 * mm), Paragraph('Billed to', styles['Heading4']),
              Paragraph(safe_para(f'{safe_text(org.name)}<br/>{safe_text(org.address)}<br/>{safe_text(org.city)} {safe_text(org.state)}'),
                        styles['Normal']), Spacer(1, 6 * mm)]
    rows = [['Description', 'Qty', 'Rate', 'Amount']]
    for line in invoice.lines or []:
        rate = '' if line.get('unit_price') in (None, '') else money(line['unit_price'])
        if line.get('kind') in ('gst', 'rounding'):
            continue
        rows.append([Paragraph(safe_para(str(line.get('label', ''))), styles['Normal']),
                     str(Decimal(line.get('quantity', 0)).normalize()), rate, money(line.get('amount', 0))])
    rows.append(['', '', 'Taxable value', money(invoice.amount)])
    for label, amount in gst_split(invoice, org.state):
        rows.append(['', '', f'{label} @ {Decimal(invoice.gst_rate) * 100:.0f}%' if len(gst_split(invoice, org.state)) == 1
                     else f'{label}', money(amount)])
    rows.append(['', '', 'Total', money(invoice.total_amount)])
    table = Table(rows, colWidths=[85 * mm, 20 * mm, 35 * mm, 30 * mm])
    table.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')), ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                               ('FONTNAME', (2, -1), (-1, -1), 'Helvetica-Bold'), ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
                               ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#cbd5e0')), ('FONTSIZE', (0, 0), (-1, -1), 9)]))
    story += [table, Spacer(1, 6 * mm)]
    if invoice.status == 'paid':
        story.append(Paragraph(safe_para(f'Paid on {invoice.paid_date:%d %b %Y}'
                                         + (f' by {safe_text(invoice.payment_method)}' if invoice.payment_method else '')
                                         + (f' (ref {safe_text(invoice.transaction_id)})' if invoice.transaction_id else '')), styles['Normal']))
    if invoice.notes:
        story.append(Paragraph(safe_para(invoice.notes), small))
    story.append(Paragraph('This is a computer generated invoice.', small))
    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, title=f'Invoice {invoice.invoice_number}').build(story)
    return buffer.getvalue()
