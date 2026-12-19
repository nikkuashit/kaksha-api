"""
Bulk student + parent import from Excel (.xlsx) / CSV.

Pipeline (all pure functions except `execute_import`):

    parse_upload(filename, data)      -> [(row_number, {column: text})]   (never trusts the file)
    validate_rows(org, rows, update)  -> (results, summary)               (no database writes)
    execute_import(...)               -> per-row created/updated/skipped/failed + credentials

Students are created through the normal model path (Student.all_objects.create), so
post_save hooks such as the ID-card auto-issue run exactly as for a one-by-one admission.
Each row is its own atomic block: a bad row never blocks the good ones.
"""
import csv
import io
import logging
import re
import zipfile
from datetime import date, datetime, timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models.functions import Lower

from accounts.models import UserProfile
from accounts.utils import generate_password, generate_username
from tenants.branding import student_email_domain

from .models import Grade, Parent, Section, Student, StudentEnrollment, StudentParent

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- limits
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2000
MAX_SCANNED_ROWS = 20000          # blank rows included, stops "1 million empty rows" sheets
MAX_COLUMNS = 60
MAX_ZIP_ENTRIES = 200
MAX_UNCOMPRESSED_BYTES = 60 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200

REQUIRED_COLUMNS = ['first_name', 'last_name', 'admission_number', 'date_of_birth', 'gender', 'grade', 'section']
OPTIONAL_COLUMNS = [
    'roll_number', 'father_name', 'mother_name', 'guardian_name', 'parent_phone', 'parent_email',
    'address', 'blood_group', 'admission_date', 'messaging_consent', 'rte', 'rte_reference_no', 'social_category',
]
ALL_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

EXAMPLE_ROW = {
    'first_name': 'Aarav', 'last_name': 'Sharma', 'admission_number': 'SAMPLE-001',
    'date_of_birth': '2015-06-15', 'gender': 'male', 'grade': '5', 'section': 'A',
    'roll_number': '12', 'father_name': 'Rakesh Sharma', 'mother_name': 'Sunita Sharma',
    'guardian_name': '', 'parent_phone': '9876543210', 'parent_email': 'rakesh@example.com',
    'address': '12 Station Road, Korba', 'blood_group': 'B+', 'admission_date': '2024-04-01',
    'messaging_consent': '', 'rte': '', 'rte_reference_no': '', 'social_category': '',
}
# Rows carrying this admission number are the untouched template example and are ignored.
EXAMPLE_ADMISSION_NUMBER = 'sample-001'

ALIASES = {
    'firstname': 'first_name', 'first': 'first_name', 'student_first_name': 'first_name',
    'lastname': 'last_name', 'last': 'last_name', 'surname': 'last_name', 'student_last_name': 'last_name',
    'admission_no': 'admission_number', 'admission_num': 'admission_number', 'admissionnumber': 'admission_number',
    'adm_no': 'admission_number', 'admission': 'admission_number',
    'dob': 'date_of_birth', 'birth_date': 'date_of_birth', 'dateofbirth': 'date_of_birth',
    'class': 'grade', 'standard': 'grade', 'std': 'grade',
    'roll': 'roll_number', 'roll_no': 'roll_number',
    'father': 'father_name', 'fathers_name': 'father_name', 'father_s_name': 'father_name',
    'mother': 'mother_name', 'mothers_name': 'mother_name', 'mother_s_name': 'mother_name',
    'guardian': 'guardian_name',
    'phone': 'parent_phone', 'parent_mobile': 'parent_phone', 'mobile': 'parent_phone', 'parent_contact': 'parent_phone',
    'email': 'parent_email',
    'bloodgroup': 'blood_group',
    'date_of_admission': 'admission_date', 'admission_dt': 'admission_date',
    'consent': 'messaging_consent', 'whatsapp_sms_consent': 'messaging_consent',
    'consent_for_whatsapp_sms': 'messaging_consent',
    'rte_admission': 'rte', 'rte_quota': 'rte', 'rte_ref': 'rte_reference_no', 'rte_reference': 'rte_reference_no',
    'rte_no': 'rte_reference_no', 'category': 'social_category', 'caste_category': 'social_category',
}

FIELD_MAX = {
    'first_name': 100, 'last_name': 100, 'admission_number': 50, 'roll_number': 20,
    'address': 255, 'grade': 100, 'section': 10, 'parent_phone': 40, 'parent_email': 254,
    'father_name': 200, 'mother_name': 200, 'guardian_name': 200, 'messaging_consent': 10,
    'rte': 10, 'rte_reference_no': 60, 'social_category': 20,
}

GENDERS = {
    'male': 'male', 'm': 'male', 'boy': 'male',
    'female': 'female', 'f': 'female', 'girl': 'female',
    'other': 'other', 'others': 'other', 'o': 'other',
}
BLOOD_GROUPS = {'A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-'}


class ImportFileError(Exception):
    """The upload itself is unusable (wrong type, too big, missing columns...)."""

    def __init__(self, message, status=400, code='invalid_file'):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# --------------------------------------------------------------------------- text helpers
_CTRL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f]')
_FORMULA_PREFIX = '=+-@\t\r\n '


def clean_text(value):
    """Cell value -> plain stripped string. Never raises."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat(sep=' ')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if value != value or value in (float('inf'), float('-inf')):
            return ''
        return str(int(value)) if value == int(value) else repr(value)
    if isinstance(value, bytes):
        value = value.decode('utf-8', 'replace')
    return _CTRL.sub(' ', str(value)).strip()


def safe_cell(value):
    """Formula-injection guard for anything we write to a sheet: strip leading = + - @."""
    text = '' if value is None else str(value)
    return text.lstrip(_FORMULA_PREFIX)


def _norm_header(text):
    text = clean_text(text).lower()
    text = re.sub(r"[\s\-./']+", '_', text)
    text = re.sub(r'[^a-z0-9_]', '', text)
    return re.sub(r'_+', '_', text).strip('_')


# --------------------------------------------------------------------------- parsing
def _check_zip(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ImportFileError('This Excel file has too many internal parts and was rejected.')
            total = 0
            for info in infos:
                if info.flag_bits & 0x1:
                    raise ImportFileError('Password-protected Excel files are not supported.')
                total += info.file_size
                if info.compress_size and info.file_size > 1024 * 1024 and \
                        info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                    raise ImportFileError('This Excel file looks like a decompression bomb and was rejected.')
            if total > MAX_UNCOMPRESSED_BYTES:
                raise ImportFileError('This Excel file expands to too much data and was rejected.')
    except zipfile.BadZipFile:
        raise ImportFileError('This is not a valid .xlsx file. Save it as "Excel Workbook (.xlsx)" and retry.')


def _xlsx_rows(data):
    _check_zip(data)
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ImportFileError('Could not read the Excel file. Make sure it is a valid .xlsx workbook.')
    try:
        ws = wb['Students'] if 'Students' in wb.sheetnames else wb.worksheets[0]
        for row in ws.iter_rows(values_only=True, max_col=MAX_COLUMNS):
            yield list(row)
    except ImportFileError:
        raise
    except Exception:
        raise ImportFileError('Could not read the Excel file. Make sure it is a valid .xlsx workbook.')
    finally:
        wb.close()


def _csv_rows(data):
    if b'\x00' in data:
        raise ImportFileError('This does not look like a CSV text file.')
    for encoding in ('utf-8-sig', 'cp1252'):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode('latin-1')
    first_line = text.split('\n', 1)[0]
    delimiter = max([',', ';', '\t'], key=first_line.count)
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            yield row[:MAX_COLUMNS]
    except csv.Error:
        raise ImportFileError('Could not parse the CSV file.')


def detect_file_type(filename, data):
    name = (filename or '').lower()
    if name.endswith('.xlsx'):
        if not data.startswith(b'PK'):
            raise ImportFileError('This is not a valid .xlsx file.')
        return 'xlsx'
    if name.endswith('.csv'):
        return 'csv'
    raise ImportFileError('Only .xlsx and .csv files are supported (old .xls files must be re-saved as .xlsx).')


def parse_upload(filename, data):
    """-> (file_type, [(row_number, {column: text})], ignored_columns). Row numbers are sheet rows."""
    if len(data) > MAX_FILE_BYTES:
        raise ImportFileError('File is larger than 5 MB.', status=413, code='file_too_large')
    if not data:
        raise ImportFileError('The file is empty.')
    file_type = detect_file_type(filename, data)
    source = _xlsx_rows(data) if file_type == 'xlsx' else _csv_rows(data)

    header_map = None
    ignored = []
    rows = []
    scanned = 0
    for number, cells in enumerate(source, start=1):
        scanned += 1
        if scanned > MAX_SCANNED_ROWS:
            raise ImportFileError(f'The sheet has too many rows (limit {MAX_ROWS} students per file).', code='too_many_rows')
        if header_map is None:
            if not any(clean_text(c) for c in cells):
                continue
            header_map = {}
            for idx, cell in enumerate(cells):
                raw = clean_text(cell)
                if not raw:
                    continue
                key = _norm_header(raw)
                key = key if key in ALL_COLUMNS else ALIASES.get(key, key)
                if key in ALL_COLUMNS and key not in header_map.values():
                    header_map[idx] = key
                else:
                    ignored.append(raw[:60])
            missing = [c for c in REQUIRED_COLUMNS if c not in header_map.values()]
            if missing:
                raise ImportFileError('Missing required column(s): ' + ', '.join(missing) + '. Download the template to see the expected headers.',
                                      code='missing_columns')
            continue
        values = {col: clean_text(cells[idx]) if idx < len(cells) else '' for idx, col in header_map.items()}
        if not any(values.values()):
            continue
        rows.append((number, values))
        if len(rows) > MAX_ROWS:
            raise ImportFileError(f'The file has more than {MAX_ROWS} student rows. Split it into smaller files.', code='too_many_rows')
    if header_map is None:
        raise ImportFileError('The file has no header row.', code='missing_columns')
    if not rows:
        raise ImportFileError('The file has a header but no student rows.', code='no_rows')
    return file_type, rows, ignored


# --------------------------------------------------------------------------- field parsers
_DATE_FORMATS = ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%Y/%m/%d', '%d %b %Y', '%d-%b-%Y', '%d %B %Y')


def parse_date(text):
    text = text.strip()
    if re.fullmatch(r'\d{5}', text) and 1 <= int(text) <= 80000:  # Excel serial number
        return date(1899, 12, 30) + timedelta(days=int(text))
    text = re.sub(r'[ T]00:00:00$', '', text)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def normalize_phone(raw):
    """10-digit Indian mobile/landline number or None."""
    s = re.sub(r'[\s\-().]', '', raw or '')
    if s.startswith('+'):
        s = s[1:]
    if not s.isdigit():
        return None
    if len(s) == 12 and s.startswith('91'):
        s = s[2:]
    elif len(s) == 11 and s.startswith('0'):
        s = s[1:]
    return s if len(s) == 10 and s[0] != '0' else None


def norm_grade(text):
    t = re.sub(r'\s+', ' ', (text or '').strip().lower())
    t = re.sub(r'^(class|grade|std|standard)\s*[-:.]?\s*', '', t)
    return t.strip()


def split_name(full, fallback_last):
    parts = full.split()
    if len(parts) >= 2:
        return ' '.join(parts[:-1])[:100], parts[-1][:100]
    return (parts[0][:100] if parts else ''), (fallback_last or '')[:100]


# --------------------------------------------------------------------------- lookup context
class _ParentIndex:
    """This school's parents by normalized phone and by e-mail."""

    def __init__(self, organization):
        self.by_phone = {}
        self.by_email = {}
        for p in Parent.all_objects.filter(organization=organization):
            self.add(p)

    def add(self, parent):
        phone = normalize_phone(parent.phone) or (parent.phone or '').strip()
        if phone:
            self.by_phone.setdefault(phone, parent)
        email = (parent.email or '').strip().lower()
        if email:
            self.by_email.setdefault(email, parent)

    def find(self, phone, email):
        """-> (parent, matched_by)"""
        if phone and phone in self.by_phone:
            return self.by_phone[phone], 'phone'
        if email and email in self.by_email:
            return self.by_email[email], 'email'
        return None, ''


def _section_index(organization):
    """(normalized grade, lowercase section name) -> Section, preferring the current academic year."""
    sections = (Section.objects.filter(academic_year__organization=organization, is_active=True,
                                       grade__is_active=True)
                .exclude(academic_year__status='completed')
                .select_related('grade', 'academic_year')
                .order_by('-academic_year__is_current', '-academic_year__start_date'))
    index = {}
    for sec in sections:
        keys = [norm_grade(sec.grade.name)]
        if sec.grade.number and sec.grade.number > 0:
            keys.append(str(sec.grade.number))
        for key in keys:
            index.setdefault((key, sec.name.strip().lower()), sec)
    return index


class _Result:
    def __init__(self, number, raw):
        self.number = number
        self.raw = raw
        self.errors = []
        self.warnings = []
        self.action = 'create'          # create | update | skip | error
        self.parsed = {}
        self.section = None
        self.existing = None            # existing Student for update/skip
        self.parent = {'match': 'none'}

    def error(self, field, message):
        self.errors.append({'field': field, 'message': message})

    def warn(self, field, message):
        self.warnings.append({'field': field, 'message': message})

    def status(self):
        if self.errors:
            return 'error'
        if self.action == 'skip':
            return 'skip'
        return 'warning' if self.warnings else 'ok'

    def public(self):
        p = self.parsed
        data = {k: self.raw.get(k, '') for k in ALL_COLUMNS}
        if p.get('gender'):
            data['gender'] = p['gender']
        return {
            'row': self.number,
            'status': self.status(),
            'action': 'error' if self.errors else self.action,
            'errors': self.errors,
            'warnings': self.warnings,
            'data': data,
            'section_label': f'{self.section.grade.name} - {self.section.name}' if self.section else '',
            'parent': self.parent,
        }


# --------------------------------------------------------------------------- validation
REMOVED_STUDENT_MESSAGE = ('This admission number belongs to a removed student. Restore that student or use '
                           'another admission number.')


def validate_rows(organization, rows, update_existing=False, section_lookup=None):
    """Validate parsed rows against this school. Writes nothing. -> (results, summary).

    ``section_lookup(raw, grade_text, section_text) -> (section or None, grade_known)`` replaces the database
    section index (the onboarding import resolves classes defined in the same workbook)."""
    sections = _section_index(organization) if section_lookup is None else {}
    adm_keys = {values.get('admission_number', '').strip().lower() for _, values in rows}
    existing = {
        s.adm_lower: s for s in Student.all_objects.filter(organization=organization)
        .annotate(adm_lower=Lower('admission_number')).filter(adm_lower__in=adm_keys)
    }
    parents = _ParentIndex(organization)
    rolls = {}
    for sid, roll in Student.all_objects.filter(organization=organization, status='active') \
            .exclude(roll_number='').values_list('current_section_id', 'roll_number'):
        rolls.setdefault(sid, set()).add(roll.lower())

    seen_adm = {}
    pending_by_phone, pending_by_email = {}, {}
    new_parent_keys, existing_parent_ids = set(), set()
    today = date.today()
    results = []

    for number, raw in rows:
        r = _Result(number, raw)
        results.append(r)
        p = r.parsed

        for field in REQUIRED_COLUMNS:
            if not raw.get(field, '').strip():
                r.error(field, f'{field} is required')
        for field, limit in FIELD_MAX.items():
            if len(raw.get(field, '')) > limit:
                r.error(field, f'{field} is too long (max {limit} characters)')

        adm = raw.get('admission_number', '').strip()
        adm_key = adm.lower()
        if adm_key == EXAMPLE_ADMISSION_NUMBER:
            r.action = 'skip'
            r.warn('admission_number', 'Template example row ignored')
            continue

        # ---- admission number: duplicates in file / database
        if adm:
            if adm_key in seen_adm:
                r.error('admission_number', f'Duplicate admission number in file (first used on row {seen_adm[adm_key]})')
            else:
                seen_adm[adm_key] = number
            if adm_key in existing:
                r.existing = existing[adm_key]
                if getattr(r.existing, 'deleted_at', None) is not None:
                    r.error('admission_number', REMOVED_STUDENT_MESSAGE)
                elif update_existing:
                    r.action = 'update'
                    r.warn('admission_number', 'Already exists - the student will be updated')
                else:
                    r.action = 'skip'
                    r.warn('admission_number', 'Already exists - this row will be skipped')

        # ---- dates / gender
        dob_text = raw.get('date_of_birth', '').strip()
        if dob_text:
            dob = parse_date(dob_text)
            if dob is None:
                r.error('date_of_birth', 'Invalid date (use YYYY-MM-DD or DD/MM/YYYY)')
            elif dob > today:
                r.error('date_of_birth', 'Date of birth is in the future')
            else:
                p['date_of_birth'] = dob
                age = (today - dob).days / 365.25
                if age < 2 or age > 25:
                    r.warn('date_of_birth', f'Unusual age ({age:.0f} years) - please check the date')
        gender_text = raw.get('gender', '').strip()
        if gender_text:
            gender = GENDERS.get(gender_text.lower())
            if gender:
                p['gender'] = gender
            else:
                r.error('gender', 'Gender must be male, female or other')
        adm_date_text = raw.get('admission_date', '').strip()
        if adm_date_text:
            adm_date = parse_date(adm_date_text)
            if adm_date is None:
                r.error('admission_date', 'Invalid date (use YYYY-MM-DD or DD/MM/YYYY)')
            else:
                p['admission_date'] = adm_date
                if adm_date > today:
                    r.warn('admission_date', 'Admission date is in the future')

        # ---- grade / section
        grade_text, section_text = raw.get('grade', '').strip(), raw.get('section', '').strip()
        if grade_text and section_text:
            if section_lookup is not None:
                section, known_grade = section_lookup(raw, grade_text, section_text)
            else:
                section = sections.get((norm_grade(grade_text), section_text.lower()))
                known_grade = section is None and any(k[0] == norm_grade(grade_text) for k in sections)
            if section is None:
                r.error('section' if known_grade else 'grade',
                        f'Section "{section_text}" not found in this grade' if known_grade
                        else f'Grade "{grade_text}" not found in this school')
            else:
                r.section = section
                roll = raw.get('roll_number', '').strip().lower()
                if roll:
                    if roll in rolls.get(section.id, set()) and not (r.existing and r.existing.current_section_id == section.id
                                                                     and r.existing.roll_number.lower() == roll):
                        r.warn('roll_number', f'Roll number {raw["roll_number"]} is already used in this section')
                    rolls.setdefault(section.id, set()).add(roll)

        # ---- blood group
        bg = raw.get('blood_group', '').strip().upper().replace(' ', '')
        if bg:
            if bg in BLOOD_GROUPS:
                p['blood_group'] = bg
            else:
                r.warn('blood_group', 'Unrecognised blood group - it will be left blank')

        # ---- RTE quota and social category (both optional; blank leaves the school's existing record unchanged)
        _validate_category(r, raw, p)

        # ---- parent
        _validate_parent(r, raw, parents, pending_by_phone, pending_by_email, new_parent_keys, existing_parent_ids)

        if r.errors:
            r.action = 'error' if r.action in ('create', 'update') else r.action

    from .duplicates import annotate_import_rows
    possible_duplicates = annotate_import_rows(organization, results)
    summary = _summarise(results, new_parent_keys, existing_parent_ids)
    summary['possible_duplicates'] = possible_duplicates
    return results, summary


def _validate_parent(r, raw, parents, pending_by_phone, pending_by_email, new_keys, existing_ids):
    names = [(rel, raw.get(f'{rel}_name', '').strip()) for rel in ('father', 'mother', 'guardian')]
    named = [(rel, n) for rel, n in names if n]
    phone_text = raw.get('parent_phone', '').strip()
    email = raw.get('parent_email', '').strip().lower()

    phone = None
    if phone_text:
        phone = normalize_phone(phone_text)
        if phone is None:
            r.error('parent_phone', 'Invalid phone number (expected 10 digits)')
    if email:
        try:
            validate_email(email)
        except DjangoValidationError:
            r.error('parent_email', 'Invalid email address')
            email = ''

    if not (named or phone_text or email):
        r.warn('parent_phone', 'No parent information - the student will have no parent linked')
        return
    if len(named) > 1:
        r.warn(f'{named[1][0]}_name',
               f'Only one parent login is created per row: using {named[0][0]}_name, {named[1][0]}_name is ignored')

    relation, name = named[0] if named else ('guardian', '')
    last_fallback = raw.get('last_name', '')
    if name:
        first, last = split_name(name, last_fallback)
    else:
        first, last = 'Parent', last_fallback[:100]
        r.warn('father_name', 'No parent name given - using "Parent" as the name')

    existing, matched_by = parents.find(phone, email)
    pending = None
    if existing is None:
        pending = pending_by_phone.get(phone) if phone else None
        pending = pending or (pending_by_email.get(email) if email else None)

    info = {'name': f'{first} {last}'.strip(), 'relation': relation, 'phone': phone or '', 'email': email}
    if existing is not None:
        info.update(match='existing', parent_id=str(existing.id), matched_by=matched_by,
                    existing_name=f'{existing.first_name} {existing.last_name}'.strip())
        if matched_by == 'email' and phone and normalize_phone(existing.phone) != phone:
            r.warn('parent_phone', 'Matched an existing parent by email but the phone differs - the existing record is used')
    elif pending is not None:
        info.update(match='existing', shared_in_file=True, matched_by='file')
    else:
        info.update(match='new')
        if phone is None and not r.errors_for('parent_phone'):
            r.error('parent_phone', 'parent_phone is required to create a parent login')
    r.parent = info
    consent = None
    try:
        from notifications.hub.consent import parse_yes_no
        consent = parse_yes_no(raw.get('messaging_consent', ''))
    except ValueError:
        r.warn('messaging_consent', 'Consent for WhatsApp/SMS must be Yes or No - ignored')
    r.parsed['parent'] = {'first_name': first, 'last_name': last, 'relation': relation, 'phone': phone or '',
                          'email': email, 'consent': consent}

    if r.errors or r.action == 'skip':
        return
    if existing is not None:
        existing_ids.add(existing.id)
    elif pending is None:
        key = phone or email
        new_keys.add(key)
        if phone:
            pending_by_phone[phone] = key
        if email:
            pending_by_email[email] = key


def _errors_for(self, field):
    return [e for e in self.errors if e['field'] == field]


_Result.errors_for = _errors_for


def _summarise(results, new_parent_keys, existing_parent_ids):
    errors = sum(1 for r in results if r.errors)
    valid = [r for r in results if not r.errors and r.action in ('create', 'update')]
    return {
        'total': len(results),
        'valid': len(valid),
        'errors': errors,
        'warnings': sum(1 for r in results if r.warnings and not r.errors),
        'skipped': sum(1 for r in results if not r.errors and r.action == 'skip'),
        'to_create': sum(1 for r in valid if r.action == 'create'),
        'to_update': sum(1 for r in valid if r.action == 'update'),
        'new_parents': len(new_parent_keys),
        'existing_parents': len(existing_parent_ids),
    }


# --------------------------------------------------------------------------- execution
class _RowFailed(Exception):
    pass


CREDENTIAL_HEADERS = [
    'admission_number', 'student_name', 'grade', 'section', 'student_username', 'student_password',
    'parent_name', 'parent_relation', 'parent_phone', 'parent_username', 'parent_password', 'parent_account',
]


def credentials_csv(rows, header=True):
    """CSV text of the generated logins, every cell sanitised against formula injection.
    Chunks are meant to be concatenated: only the first one carries the header row."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\r\n')
    if header:
        writer.writerow(CREDENTIAL_HEADERS)
    for row in rows:
        writer.writerow([safe_cell(row.get(h, '')) for h in CREDENTIAL_HEADERS])
    return buf.getvalue()


def execute_import(organization, acting_user, rows, update_existing=False, dry_run=False, offset=0, limit=None):
    """
    Validate then write, one atomic block per row.

    Only results[offset:offset+limit] are written (the whole file is still validated, so duplicate and
    parent-sharing checks see every row). Retrying a slice is safe: rows already created now exist and
    come back as 'skipped'.

    -> {'rows': [...], 'summary': {...}, 'credentials': [dict, ...], 'total': int}
    `credentials` holds plaintext passwords: the caller must hand it to the client once and never store it.
    """
    results, validation = validate_rows(organization, rows, update_existing)
    parents = _ParentIndex(organization)
    acting_profile = getattr(acting_user, 'profile', None) if acting_user else None
    counts = dict(created=0, updated=0, skipped=0, failed=0, parents_created=0, parents_linked=0)
    out, credentials = [], []

    end = len(results) if limit is None else offset + limit
    for r in results[offset:end]:
        entry = {'row': r.number, 'admission_number': r.raw.get('admission_number', ''),
                 'name': f"{r.raw.get('first_name', '')} {r.raw.get('last_name', '')}".strip()}
        if r.errors:
            counts['failed'] += 1
            entry.update(status='failed', message='; '.join(e['message'] for e in r.errors), errors=r.errors)
        elif r.action == 'skip':
            counts['skipped'] += 1
            entry.update(status='skipped', message=(r.warnings[0]['message'] if r.warnings else 'Skipped'))
        elif dry_run:
            entry.update(status='would_update' if r.action == 'update' else 'would_create',
                         message='Dry run - nothing was written')
            counts['updated' if r.action == 'update' else 'created'] += 1
        else:
            try:
                with transaction.atomic():
                    outcome = _write_row(organization, acting_profile, r, parents)
            except Exception as exc:  # noqa: BLE001 - one bad row must never stop the run
                if not isinstance(exc, _RowFailed):
                    logger.exception('Student import row %s failed', r.number)
                counts['failed'] += 1
                entry.update(status='failed', errors=[],
                             message=str(exc) if isinstance(exc, _RowFailed) else 'Could not save this row (database error).')
            else:
                if outcome['parent_obj'] is not None:
                    parents.add(outcome['parent_obj'])
                counts['updated' if r.action == 'update' else 'created'] += 1
                counts['parents_created'] += 1 if outcome['parent_created'] else 0
                counts['parents_linked'] += 1 if outcome['parent_obj'] is not None else 0
                if outcome['credentials']:
                    credentials.append(outcome['credentials'])
                entry.update(status='updated' if r.action == 'update' else 'created', student_id=str(outcome['student'].id),
                             message='Student updated' if r.action == 'update' else 'Student created')
        out.append(entry)

    summary = dict(validation, **counts, total=len(results))
    return {'rows': out, 'summary': summary, 'credentials': credentials, 'total': len(results)}


def create_parent(organization, pinfo, address='', is_primary_contact=True):
    """New Parent + login (the one path every import uses). pinfo: first_name, last_name, relation, phone, email.
    -> (parent, username, plaintext password)"""
    username = generate_username('parent', pinfo['phone'])
    password = generate_password()
    puser = User.objects.create_user(
        username=username, email=pinfo['email'], password=password,
        first_name=pinfo['first_name'][:150], last_name=pinfo['last_name'][:150], is_active=True, is_staff=False,
    )
    pprofile = UserProfile(user=puser, role='parent', organization=organization,
                           phone=pinfo['phone'], must_change_password=True)
    pprofile._skip_parent_signal = True
    pprofile.save()
    parent = Parent.all_objects.create(
        organization=organization, user_profile=pprofile, first_name=pinfo['first_name'],
        last_name=pinfo['last_name'], relation=pinfo['relation'], email=pinfo['email'], phone=pinfo['phone'],
        address_line1=address, city='', state='', postal_code='', is_primary_contact=is_primary_contact,
        is_active=True,
    )
    return parent, username, password


def _write_row(organization, acting_profile, r, parents, consent_source='import'):
    p, raw, section = r.parsed, r.raw, r.section
    academic_year = section.academic_year
    admission_date = p.get('admission_date') or date.today()
    address = raw.get('address', '').strip()

    if r.action == 'update':
        student = r.existing
        student = Student.all_objects.get(pk=student.pk)
        _update_student(student, r, section, acting_profile, admission_date if p.get('admission_date') else None)
        student_username = student.user_profile.user.username if student.user_profile_id else ''
        student_password = ''
    else:
        student_username = generate_username('student', raw['admission_number'].strip())
        student_password = generate_password()
        student_email = f'{student_username}@{student_email_domain()}'
        user = User.objects.create_user(
            username=student_username, email=student_email, password=student_password,
            first_name=raw['first_name'][:150], last_name=raw['last_name'][:150], is_active=True, is_staff=False,
        )
        profile = UserProfile(
            user=user, role='student', organization=organization,
            admission_no=raw['admission_number'].strip(), roll_no=raw.get('roll_number', '').strip(),
            address=address, date_of_birth=p['date_of_birth'], gender=p['gender'], must_change_password=True,
        )
        profile._skip_student_signal = True  # we create the Student ourselves, below
        profile.save()
        student = Student.all_objects.create(
            organization=organization, user_profile=profile, current_section=section, academic_year=academic_year,
            admission_number=raw['admission_number'].strip(), roll_number=raw.get('roll_number', '').strip(),
            first_name=raw['first_name'], last_name=raw['last_name'], date_of_birth=p['date_of_birth'],
            gender=p['gender'], email=student_email, address_line1=address, city='', state='', postal_code='',
            admission_date=admission_date, blood_group=p.get('blood_group', ''), status='active',
        )
        StudentEnrollment.objects.create(
            student=student, grade=section.grade, section=section, academic_year=academic_year,
            roll_number=raw.get('roll_number', '').strip(), enrolled_date=admission_date, status='active',
            is_current=True, enrolled_by=acting_profile,
        )

    _apply_category(student, organization, p)

    parent_obj, parent_created, parent_cred = None, False, None
    pinfo = p.get('parent')
    if pinfo:
        parent_obj, matched_by = parents.find(pinfo['phone'], pinfo['email'])
        parent_password = ''
        parent_username = ''
        if parent_obj is None:
            if not pinfo['phone']:
                raise _RowFailed('parent_phone is required to create a parent login')
            parent_obj, parent_username, parent_password = create_parent(organization, pinfo, address)
            parent_created = True
        else:
            if parent_obj.user_profile_id:
                parent_username = parent_obj.user_profile.user.username
        if not StudentParent.objects.filter(student=student, parent=parent_obj).exists():
            StudentParent.objects.create(
                student=student, parent=parent_obj,
                is_primary=not StudentParent.objects.filter(student=student, is_primary=True).exists(),
            )
        if pinfo.get('consent') is not None:
            from notifications.hub.consent import capture_consent
            capture_consent(parent_obj, whatsapp=pinfo['consent'], sms=pinfo['consent'], source=consent_source)
        parent_cred = {
            'parent_name': f'{parent_obj.first_name} {parent_obj.last_name}'.strip(),
            'parent_relation': parent_obj.relation, 'parent_phone': parent_obj.phone,
            'parent_username': parent_username, 'parent_password': parent_password,
            'parent_account': 'new' if parent_created else ('existing (password unchanged)' if parent_username else 'none'),
        }

    credentials = None
    if r.action == 'create' or parent_created:
        credentials = {
            'admission_number': student.admission_number, 'student_name': f'{student.first_name} {student.last_name}',
            'grade': section.grade.name, 'section': section.name,
            'student_username': student_username, 'student_password': student_password or '(unchanged)',
        }
        credentials.update(parent_cred or {'parent_account': 'none'})
    return {'student': student, 'parent_obj': parent_obj, 'parent_created': parent_created, 'credentials': credentials}


SOCIAL_CATEGORIES = {'general': 'general', 'gen': 'general', 'sc': 'sc', 'st': 'st', 'obc': 'obc', 'ews': 'ews', 'other': 'other'}


def _validate_category(r, raw, p):
    """RTE yes/no, RTE reference and social category from the sheet into ``p``. Problems are warnings, never errors."""
    rte_text = raw.get('rte', '').strip()
    if rte_text:
        try:
            from notifications.hub.consent import parse_yes_no
            p['rte'] = parse_yes_no(rte_text)
        except ValueError:
            r.warn('rte', 'RTE must be Yes or No - ignored')
    ref = raw.get('rte_reference_no', '').strip()
    if ref:
        p['rte_reference_no'] = ref[:60]
    if p.get('rte') and not (ref or (r.existing is not None and getattr(r.existing, 'admission_category_tag', None)
                                      and r.existing.admission_category_tag.rte_reference_no)):
        r.warn('rte_reference_no', 'RTE is Yes but no reference number is given - add it before the UDISE export')
    cat = raw.get('social_category', '').strip().lower()
    if cat:
        if cat in SOCIAL_CATEGORIES:
            p['social_category'] = SOCIAL_CATEGORIES[cat]
        else:
            r.warn('social_category', 'Unrecognised category - it will be left unchanged')


def _apply_category(student, organization, p):
    """Write the RTE tag (welfare, the one source of RTE) and the social category (compliance profile)."""
    if p.get('rte') is not None or p.get('rte_reference_no'):
        from welfare.models import StudentCategory
        tag, _ = StudentCategory.all_objects.get_or_create(student=student, defaults={'organization': organization})
        if p.get('rte') is True:
            tag.category, tag.is_rte = 'rte', True
        elif p.get('rte') is False and tag.is_rte:
            tag.is_rte = False
            if tag.category == 'rte':
                tag.category = 'general'
        if p.get('rte_reference_no'):
            tag.rte_reference_no = p['rte_reference_no']
        tag.save()
    if p.get('social_category'):
        from compliance.models import StudentStatutoryProfile
        prof, _ = StudentStatutoryProfile.all_objects.get_or_create(student=student, defaults={'organization': organization})
        prof.social_category = p['social_category']
        prof.save(update_fields=['social_category', 'updated_at'])


def _update_student(student, r, section, acting_profile, admission_date):
    p, raw = r.parsed, r.raw
    student.first_name = raw['first_name']
    student.last_name = raw['last_name']
    student.date_of_birth = p['date_of_birth']
    student.gender = p['gender']
    if raw.get('roll_number', '').strip():
        student.roll_number = raw['roll_number'].strip()
    if raw.get('address', '').strip():
        student.address_line1 = raw['address'].strip()
    if p.get('blood_group'):
        student.blood_group = p['blood_group']
    if admission_date:
        student.admission_date = admission_date

    if student.current_section_id != section.id:
        year = section.academic_year
        current = StudentEnrollment.objects.filter(student=student, is_current=True).first()
        same_year = StudentEnrollment.objects.filter(student=student, academic_year=year).first()
        if same_year is not None:
            same_year.grade, same_year.section = section.grade, section
            same_year.roll_number = student.roll_number
            same_year.is_current = True
            same_year.save()
        else:
            if current is not None:
                current.is_current = False
                current.status = 'promoted'
                current.exit_reason = 'promoted'
                current.exit_date = date.today()
                current.save()
            StudentEnrollment.objects.create(
                student=student, grade=section.grade, section=section, academic_year=year,
                roll_number=student.roll_number, enrolled_date=date.today(), status='active',
                is_current=True, enrolled_by=acting_profile,
            )
        student.current_section = section
        student.academic_year = year
    student.save()

    profile = student.user_profile
    if profile is not None:
        profile.date_of_birth = student.date_of_birth
        profile.gender = student.gender
        profile.roll_no = student.roll_number[:20]
        profile._skip_student_signal = True
        profile.save()
        user = profile.user
        user.first_name, user.last_name = student.first_name[:150], student.last_name[:150]
        user.save(update_fields=['first_name', 'last_name'])


# --------------------------------------------------------------------------- template
def build_template(file_type):
    """-> (bytes, content_type, filename)"""
    if file_type == 'csv':
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator='\r\n')
        writer.writerow(ALL_COLUMNS)
        writer.writerow([safe_cell(EXAMPLE_ROW[c]) for c in ALL_COLUMNS])
        return buf.getvalue().encode('utf-8-sig'), 'text/csv', 'kaksha_student_import_template.csv'

    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = 'Students'
    ws.append(ALL_COLUMNS)
    ws.append([safe_cell(EXAMPLE_ROW[c]) for c in ALL_COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 20
    for row in ws.iter_rows(min_row=2, max_row=2):
        for cell in row:
            cell.number_format = '@'
    info = wb.create_sheet('Instructions')
    info.append(['Column', 'Required', 'Notes'])
    notes = {
        'first_name': 'Student first name', 'last_name': 'Student last name',
        'admission_number': 'Unique per school. Format the column as Text to keep leading zeros.',
        'date_of_birth': 'YYYY-MM-DD or DD/MM/YYYY', 'gender': 'male, female or other',
        'grade': 'Grade name or number as set up in this school, e.g. 5 or Class 5',
        'section': 'Section name, e.g. A', 'roll_number': 'Optional',
        'father_name': 'Optional. One parent login is created per row (father, else mother, else guardian).',
        'mother_name': 'Optional', 'guardian_name': 'Optional',
        'parent_phone': '10-digit mobile. Siblings sharing a phone share one parent login.',
        'parent_email': 'Optional', 'address': 'Optional', 'blood_group': 'Optional, e.g. B+',
        'admission_date': 'Optional, defaults to today',
        'messaging_consent': 'Optional. Yes if the parent agreed to WhatsApp/SMS notices, No if not. Blank leaves it unchanged.',
        'rte': 'Optional. Yes if admitted under the RTE 25% quota, No if not. Blank leaves it unchanged.',
        'rte_reference_no': 'Optional. The RTE allotment number (needed for the UDISE export when RTE is Yes).',
        'social_category': 'Optional: general, sc, st, obc, ews or other.',
    }
    for col in ALL_COLUMNS:
        info.append([col, 'yes' if col in REQUIRED_COLUMNS else 'no', notes[col]])
    info.append([])
    info.append(['The first sheet is imported. The SAMPLE-001 example row is ignored; delete or overwrite it.'])
    out = io.BytesIO()
    wb.save(out)
    return (out.getvalue(),
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'kaksha_student_import_template.xlsx')
