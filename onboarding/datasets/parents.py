"""Additional guardians and the links between parents and students. Natural key: admission number + phone (or e-mail).

The Students sheet creates ONE parent per student. This sheet adds more (a second guardian, a driver, grandparents)
and sets what each link allows (primary contact, custody, pickup, emergency contact, portal access, call order).
Parents are found by phone, then e-mail, exactly like the student import, so a parent already created from the
Students sheet (or shared by siblings) is reused, never duplicated. Links are only added or updated, never ended or
deleted. A parent record is shared between its children, so name and relation of an existing parent are not
changed from here; contact details are only filled in or corrected.
"""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email

from academics import student_import as si
from academics.models import Parent, StudentParent

from ..registry import Column, Dataset, RowError, register
from . import _people as people

RELATIONS = ('father', 'mother', 'guardian', 'other')
ALIASES = {'dad': 'father', 'papa': 'father', 'mom': 'mother', 'mum': 'mother', 'mummy': 'mother',
           'grandfather': 'other', 'grandmother': 'other', 'uncle': 'other', 'aunt': 'other', 'brother': 'other',
           'sister': 'other', 'driver': 'other', 'relative': 'other'}
FLAGS = ('is_primary', 'has_custody', 'can_pickup', 'is_emergency_contact', 'lives_with', 'portal_access')
FLAG_FIELD = {'is_primary': 'is_primary', 'has_custody': 'has_custody', 'can_pickup': 'can_pickup',
              'is_emergency_contact': 'is_emergency_contact', 'lives_with': 'lives_with',
              'portal_access': 'portal_access'}


def _flag_col(name, label, help_text, **kw):
    return Column(name, label, type='bool', example='', help=help_text + ' Blank keeps the current value.', **kw)


class ParentsDataset(Dataset):
    key = 'parents'
    label = 'Parents and guardians'
    description = ('Extra parents or guardians for a student, and what each may do (pickup, emergency contact, custody). '
                   'The first parent is already created from the Students sheet.')
    feeds = 'Parent portal, pickup and safety checks, emergency contacts, communication'
    sheet_name = 'Parents'
    order = 50
    depends_on = ('students',)
    natural_key = ('admission_number', 'phone', 'email')
    module_link = '/admin/parents'
    columns = (
        Column('admission_number', 'Student admission number', required=True, max_length=50, example='EXAMPLE-001',
               aliases=('admission_number', 'admission_no', 'adm_no', 'student_admission_number'),
               help='Admission number of the student, from the Students sheet or already in Kaksha.'),
        Column('parent_name', 'Parent name', required=True, max_length=200, example='Example Guardian',
               aliases=('name', 'guardian_name', 'full_name'),
               help='Full name. Used when a new parent is created; an existing parent keeps their name.'),
        Column('relationship', 'Relationship', required=True, type='choice', choices=RELATIONS,
               choice_aliases=ALIASES, example='guardian', aliases=('relation',),
               help='father, mother, guardian or other (other is saved as guardian).'),
        Column('phone', 'Phone', max_length=40, example='9876500000', aliases=('mobile', 'parent_phone'),
               help='10-digit mobile. Finds the parent if they already exist; needed to create a new parent login. '
                    'Give the phone or the e-mail.'),
        Column('email', 'Email', max_length=254, example='', aliases=('parent_email',),
               help='Optional if a phone is given. Also used to find an existing parent.'),
        _flag_col('is_primary', 'Primary contact', 'Yes makes this the primary contact of the student (others lose it).',
                  aliases=('is_primary', 'primary')),
        _flag_col('has_custody', 'Has custody', 'Yes if this person has legal custody.', aliases=('custody',)),
        _flag_col('can_pickup', 'Can pick up', 'Yes if this person may collect the student from school.',
                  aliases=('can_pickup', 'pickup', 'authorised_pickup')),
        _flag_col('is_emergency_contact', 'Emergency contact', 'Yes if this person is called in an emergency.',
                  aliases=('emergency', 'is_emergency_contact', 'emergency_contact')),
        _flag_col('lives_with', 'Lives with student', 'Yes if the student lives with this person.'),
        _flag_col('portal_access', 'Portal access', 'Yes lets this parent see the student in the parent app (new links default to Yes).'),
        Column('priority', 'Call order', type='int', min_value=0, max_value=999, example='', aliases=('call_order', 'priority'),
               help='1 is called first. Blank keeps the current value.'),
        Column('address', 'Address', max_length=255, example='', help='Optional.'),
        Column('occupation', 'Occupation', max_length=100, example='', help='Optional.'),
        Column('alternate_phone', 'Alternate phone', max_length=20, example='', help='Optional second number.'),
        Column('messaging_consent', 'Consent for WhatsApp/SMS (Yes/No)', type='bool', example='',
               aliases=('consent', 'whatsapp_sms_consent'),
               help='Optional. Yes if this person agreed to WhatsApp/SMS notices, No if not. Blank keeps the current value.'),
    )

    def existing_count(self, organization):
        return StudentParent.objects.filter(student__organization=organization).count()

    # ------------------------------------------------------------------ run preparation
    def prepare(self, ctx):
        rows = ctx.sheets.get(self.key, [])
        for row in rows:
            people.normalise_raw(row, columns=('admission_number', 'phone', 'alternate_phone'),
                                 number_columns=('admission_number', 'phone', 'alternate_phone'))
        ctx._parents_students = people.students_by_admission(ctx, [r.raw['admission_number'] for r in rows])
        ctx._parents_sheet_students = {people.adm_key(r.values['admission_number']): r
                                       for r in ctx.rows('students') if r.values.get('admission_number')}
        ctx._parents_pending = {}       # phone / e-mail of parents that earlier rows of this upload will create
        for r in ctx.rows('students'):
            info = (r.scratch.get('res').parsed.get('parent') if r.scratch.get('res') else None) or {}
            self._remember(ctx, info.get('phone'), info.get('email'))
        people.declare_credentials(ctx)

    @staticmethod
    def _remember(ctx, phone, email):
        for key in (phone, (email or '').lower()):
            if key:
                ctx._parents_pending[key] = True

    # ------------------------------------------------------------------ duplicate detection inside the file
    def natural_key_of(self, ctx, row):
        adm = people.adm_key(row.values.get('admission_number') or '')
        contact = si.normalize_phone(row.values.get('phone') or '') or (row.values.get('phone') or '').strip() \
            or (row.values.get('email') or '').strip().lower()
        return (adm, contact) if adm and contact else None

    # ------------------------------------------------------------------ validation
    def validate_row(self, ctx, row):
        v = row.values
        phone_text, email = v.get('phone') or '', (v.get('email') or '').strip().lower()
        phone = None
        if phone_text:
            phone = si.normalize_phone(phone_text)
            if phone is None:
                row.error('phone', 'Invalid phone number (expected 10 digits).')
        if email:
            try:
                validate_email(email)
            except DjangoValidationError:
                row.error('email', 'Invalid email address.')
                email = ''
        if not phone_text and not email and not row.has_error():
            row.error('phone', 'Give a phone number or an email, so this parent can be found again.')
        alt = v.get('alternate_phone')
        if alt and si.normalize_phone(alt) is None:
            row.error('alternate_phone', 'Invalid phone number (expected 10 digits).')

        adm = people.adm_key(v['admission_number'])
        student = ctx._parents_students.get(adm)
        sheet_student = ctx._parents_sheet_students.get(adm)
        if student is None and sheet_student is None:
            row.error('admission_number', f'Student "{v["admission_number"]}" was not found. Add the student in the '
                                          'Students sheet or fix the admission number.')
        if row.has_error():
            return

        parents = people.parent_index(ctx)
        parent, matched_by = parents.find(phone, email)
        if parent is not None:
            if matched_by == 'email' and phone and si.normalize_phone(parent.phone) != phone:
                row.warn('phone', 'Matched an existing parent by email but the phone differs - the existing record is used.')
            if parent.relation != self._relation(v['relationship']) and parent.relation:
                row.warn('relationship', f'This parent is already saved as {parent.relation}; the relationship is not changed.')
        else:
            pending = (phone and ctx._parents_pending.get(phone)) or (email and ctx._parents_pending.get(email))
            if not pending and phone is None:
                row.error('phone', 'A phone number is required to create a new parent login.')
            if not pending:
                self._remember(ctx, phone, email)
        row.scratch.update(phone=phone, email=email, adm=adm)

    @staticmethod
    def _relation(value):
        return 'guardian' if value == 'other' else value

    # ------------------------------------------------------------------ plan / apply
    @staticmethod
    def _link_values(row):
        values = {FLAG_FIELD[f]: row.values[f] for f in FLAGS if row.values.get(f) is not None}
        if row.values.get('priority') is not None:
            values['priority'] = row.values['priority']
        return values

    @staticmethod
    def _parent_values(parent, row):
        """Contact details to fill in or correct on an existing (shared) parent."""
        v, out = row.values, {}
        if v.get('address') and parent.address_line1 != v['address']:
            out['address_line1'] = v['address']
        if v.get('occupation') and parent.occupation != v['occupation']:
            out['occupation'] = v['occupation']
        if v.get('alternate_phone') and parent.alternate_phone != v['alternate_phone']:
            out['alternate_phone'] = v['alternate_phone']
        if row.scratch.get('email') and not parent.email:
            out['email'] = row.scratch['email']
        if row.scratch.get('phone') and not parent.phone:
            out['phone'] = row.scratch['phone']
        return out

    @staticmethod
    def _consent_changed(parent, row):
        want = row.values.get('messaging_consent')
        if want is None:
            return False
        from notifications.models import ChannelConsent
        status = 'opted_in' if want else 'opted_out'
        have = {c.channel: c.status for c in ChannelConsent.all_objects.filter(
            guardian=parent, channel__in=('whatsapp', 'sms'))}
        return any(have.get(ch) != status for ch in ('whatsapp', 'sms'))

    def plan_row(self, ctx, row):
        student = ctx._parents_students.get(row.scratch['adm'])
        parent, _ = people.parent_index(ctx).find(row.scratch['phone'], row.scratch['email'])
        if student is None or parent is None:
            return 'create'
        link = StudentParent.objects.filter(student=student, parent=parent).first()
        if link is None:
            return 'create'
        changed = {k: x for k, x in self._link_values(row).items() if getattr(link, k) != x}
        return 'update' if changed or self._parent_values(parent, row) or self._consent_changed(parent, row) \
            else 'unchanged'

    def apply_row(self, ctx, row):
        student = people.student_by_admission(ctx, row.values['admission_number'])
        if student is None:
            raise RowError(f'Student "{row.values["admission_number"]}" does not exist (its row in the Students sheet '
                           'may have failed).')
        parents = people.parent_index(ctx)
        phone, email = row.scratch['phone'], row.scratch['email']
        parent, _ = parents.find(phone, email)
        parent_created = False
        if parent is None:
            if not phone:
                raise RowError('A phone number is required to create a new parent login.')
            first, last = si.split_name(row.values['parent_name'], student.last_name)
            pinfo = {'first_name': first, 'last_name': last, 'relation': self._relation(row.values['relationship']),
                     'phone': phone, 'email': email}
            parent, username, password = si.create_parent(ctx.organization, pinfo, row.values.get('address') or '',
                                                          is_primary_contact=False)
            extra = {k: row.values[k] for k in ('occupation', 'alternate_phone') if row.values.get(k)}
            if extra:
                for k, x in extra.items():
                    setattr(parent, k, x)
                parent.save(update_fields=list(extra))
            parents.add(parent)
            parent_created = True
            section = student.current_section
            people.add_credentials(ctx, {
                'admission_number': student.admission_number, 'student_name': f'{student.first_name} {student.last_name}',
                'grade': section.grade.name if section else '', 'section': section.name if section else '',
                'student_username': '', 'student_password': '(unchanged)',
                'parent_name': f'{parent.first_name} {parent.last_name}'.strip(), 'parent_relation': parent.relation,
                'parent_phone': parent.phone, 'parent_username': username, 'parent_password': password,
                'parent_account': 'new',
            })
        changed_parent = {} if parent_created else self._parent_values(parent, row)
        for k, x in changed_parent.items():
            setattr(parent, k, x)
        if changed_parent:
            parent.save(update_fields=[*changed_parent, 'updated_at'])

        wanted = self._link_values(row)
        link = StudentParent.objects.filter(student=student, parent=parent).first()
        if link is None:
            link = StudentParent.objects.create(student=student, parent=parent, **wanted)
            link_changed, created = True, True
        else:
            diff = {k: x for k, x in wanted.items() if getattr(link, k) != x}
            for k, x in diff.items():
                setattr(link, k, x)
            if diff:
                link.save()
            link_changed, created = bool(diff), False
        if wanted.get('is_primary'):
            StudentParent.objects.filter(student=student, is_primary=True).exclude(pk=link.pk).update(is_primary=False)
        consent_changed = False
        want = row.values.get('messaging_consent')
        if want is not None:
            from notifications.hub.consent import capture_consent
            consent_changed = bool(capture_consent(parent, whatsapp=want, sms=want, source='onboarding'))
        if created or parent_created:
            return 'created'
        return 'updated' if (link_changed or changed_parent or consent_changed) else 'unchanged'


register(ParentsDataset())
