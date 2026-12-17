"""Create the provider template map from the hub's message catalog.

    manage.py sync_template_map --from-catalog [--reset-text]
    manage.py sync_template_map --status

One MessageTemplateMap row per catalog event x channel (whatsapp, sms, voice) x language (en, hi), in DRAFT.
Rows are platform-level (one Kaksha number / DLT entity serves every school). After the provider approves a
template, set its ids and `approval_status=approved` in the Django admin; only approved rows are ever sent.
Existing rows are never overwritten (``--reset-text`` refreshes the text of DRAFT rows only).
"""
from django.core.management.base import BaseCommand

from notifications.hub import templatemap


class Command(BaseCommand):
    help = 'Create/refresh the MessageTemplateMap rows from notifications/hub/texts.py.'

    def add_arguments(self, parser):
        parser.add_argument('--from-catalog', action='store_true', help='Create the missing rows from the catalog')
        parser.add_argument('--reset-text', action='store_true', help='Also rewrite the text of DRAFT rows')
        parser.add_argument('--status', action='store_true', help='Print the approval summary')

    def handle(self, *args, **opts):
        if opts['from_catalog']:
            r = templatemap.sync_from_catalog(reset_text=opts['reset_text'])
            self.stdout.write(f"Template map: {r['created']} created, {r['updated']} updated, {r['unchanged']} unchanged.")
        if opts['status'] or not opts['from_catalog']:
            s = templatemap.approval_summary()
            self.stdout.write(f"Template map: {s['total']} rows; " + ', '.join(f'{k}={v}' for k, v in s['by_status'].items())
                              + f"; approved but incomplete={s['incomplete_approved']}")
