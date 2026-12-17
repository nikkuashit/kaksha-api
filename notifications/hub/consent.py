"""
Consent capture where guardians are created (admission form, student import, onboarding sheets).

``capture_consent(parent, whatsapp=True/False/None, sms=..., voice=..., source='admission')``:
None leaves the guardian exactly as it was (the default when the form or sheet has no such answer), True records
``opted_in``, False records ``opted_out`` (the guardian declined). A guardian who replied STOP
(source ``whatsapp_stop``) is NEVER opted back in by a form or import. Never raises into the caller; writes one
audit row per change with ids, channel and status only (no phone numbers).
"""
import logging

from tenants.audit import record_audit

from ..models_hub import ChannelConsent
from . import clock

logger = logging.getLogger('kaksha.notify')
SOURCES = ('admission', 'import', 'onboarding')
_YES = {'yes', 'y', 'true', '1', 'haan', 'ha', 'हाँ', 'हां'}
_NO = {'no', 'n', 'false', '0', 'nahi', 'नहीं'}


def parse_yes_no(value):
    """'Yes'/'No' (any case, Hindi too) -> True/False; blank -> None; anything else -> ValueError."""
    if value is None or isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return None
    if text in _YES:
        return True
    if text in _NO:
        return False
    raise ValueError(f'{value!r} is not Yes or No')


def capture_consent(parent, whatsapp=None, sms=None, voice=None, source='admission', now=None):
    """-> list of (channel, status) written. See the module docstring."""
    changed = []
    now = now or clock.now()
    for channel, answer in (('whatsapp', whatsapp), ('sms', sms), ('voice', voice)):
        if answer is None:
            continue
        status = 'opted_in' if answer else 'opted_out'
        try:
            row = ChannelConsent.all_objects.filter(guardian=parent, channel=channel).first()
            if row is not None and row.status == 'opted_out' and row.source == 'whatsapp_stop':
                continue                                   # STOP always wins
            if row is not None and row.status == status:
                continue
            if row is None:
                row = ChannelConsent(organization_id=parent.organization_id, guardian=parent, channel=channel)
            row.status, row.source = status, source[:30]
            if status == 'opted_in':
                row.opted_in_at = now
            else:
                row.opted_out_at = now
            row.save()
            changed.append((channel, status))
            record_audit(None, parent.organization_id, 'notify_consent', ('academics.Parent', str(parent.pk), ''),
                         extra={'channel': channel, 'status': status, 'source': source})
        except Exception:
            logger.exception('could not record %s consent for guardian %s', channel, parent.pk)
    return changed
