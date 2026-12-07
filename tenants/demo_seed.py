"""
Rich, believable seed data for the public demo school ("Demo Academy").

Everything here is tenant-scoped to ONE organization, deterministic (a fixed
random seed, so every reset looks the same) and relative to *today* so the demo
never looks stale. Nothing is real: e-mails use the reserved example.com domain
and phone numbers are obviously fake (+91-00000-xxxxx).

Public entry points:
    seed_demo_school(organization, principal_user, role_users)  idempotent
    wipe_demo_data(organization)                                demo org only
"""
from tenants.audit import suspend_audit
import random
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models.deletion import ProtectedError, RestrictedError
from django.utils import timezone

STUDENT_TARGET = 400
STAFF_EMAIL_DOMAIN = 'example.com'
FAKE_PHONE = '+91-00000-{:05d}'
RNG_SEED = 20260101

MALE_NAMES = [
    'Aarav', 'Vihaan', 'Arjun', 'Reyansh', 'Ayaan', 'Krishna', 'Ishaan', 'Kabir', 'Rohan', 'Aditya',
    'Dev', 'Yash', 'Atharv', 'Shaurya', 'Pranav', 'Harsh', 'Nikhil', 'Siddharth', 'Rudra', 'Tanmay',
    'Om', 'Kunal', 'Mohit', 'Parth', 'Varun', 'Hrithik', 'Sahil', 'Neel', 'Manav', 'Advait',
]
FEMALE_NAMES = [
    'Ananya', 'Diya', 'Saanvi', 'Aadhya', 'Myra', 'Anika', 'Ira', 'Kavya', 'Riya', 'Pooja',
    'Aaradhya', 'Navya', 'Sneha', 'Tanvi', 'Meera', 'Ishita', 'Prisha', 'Kiara', 'Nisha', 'Shruti',
    'Aditi', 'Pari', 'Trisha', 'Vanya', 'Sara', 'Khushi', 'Roshni', 'Simran', 'Mahi', 'Jiya',
]
SURNAMES = [
    'Sharma', 'Patel', 'Gupta', 'Singh', 'Kumar', 'Deshmukh', 'Kulkarni', 'Joshi', 'Iyer', 'Nair',
    'Reddy', 'Rao', 'Menon', 'Bose', 'Chatterjee', 'Banerjee', 'Das', 'Mehta', 'Shah', 'Jain',
    'Agarwal', 'Verma', 'Mishra', 'Pandey', 'Yadav', 'Chauhan', 'Thakur', 'Bhatt', 'Kapoor', 'Malhotra',
    'Khan', 'Ansari', 'Fernandes', 'D\'Souza', 'Gill', 'Sandhu', 'Pillai', 'Naik', 'Patil', 'Pawar',
]
FATHER_NAMES = ['Rajesh', 'Sanjay', 'Amit', 'Vikram', 'Suresh', 'Anil', 'Manoj', 'Rakesh', 'Deepak', 'Sunil',
                'Prakash', 'Ashok', 'Ramesh', 'Vinod', 'Naveen', 'Girish']
MOTHER_NAMES = ['Sunita', 'Anita', 'Kavita', 'Neha', 'Rekha', 'Priya', 'Shweta', 'Pallavi', 'Seema', 'Meena',
                'Jyoti', 'Madhuri', 'Nandini', 'Swati', 'Archana', 'Radhika']
OCCUPATIONS = ['Engineer', 'Shopkeeper', 'Doctor', 'Teacher', 'Accountant', 'Government Officer',
               'Business Owner', 'Software Professional', 'Bank Manager', 'Homemaker']

TEACHERS = [  # (first, last, subject group) - first entry is the demo teacher
    ('Meera', 'Iyer', 'MATH'), ('Rahul', 'Bansal', 'MATH'), ('Kavita', 'Joshi', 'MATH'), ('Imran', 'Sheikh', 'MATH'),
    ('Anita', 'Deshmukh', 'ENG'), ('Peter', 'Fernandes', 'ENG'), ('Shalini', 'Menon', 'ENG'),
    ('Suman', 'Mishra', 'HIN'), ('Ravi', 'Pandey', 'HIN'), ('Poonam', 'Thakur', 'HIN'),
    ('Dr. Nitin', 'Kulkarni', 'SCI'), ('Farah', 'Ansari', 'SCI'), ('Lakshmi', 'Pillai', 'SCI'),
    ('Gurpreet', 'Gill', 'SST'), ('Madhav', 'Patil', 'SST'), ('Rekha', 'Naik', 'SST'),
    ('Arvind', 'Reddy', 'COMP'), ('Tara', 'Bose', 'COMP'),
    ('Sandeep', 'Chauhan', 'PE'), ('Nandini', 'Das', 'PE'),
]
NON_TEACHING = [  # (first, last, designation, department)
    ('Vivek', 'Agarwal', 'Accountant', 'Finance'),
    ('Sheetal', 'Jain', 'Librarian', 'Library'),
    ('Mahesh', 'Yadav', 'Office Administrator', 'Administration'),
    ('Balwinder', 'Sandhu', 'Transport Coordinator', 'Transport'),
    ('Pooja', 'Kapoor', 'Receptionist', 'Administration'),
]

SUBJECTS = [  # code, name
    ('ENG', 'English'), ('HIN', 'Hindi'), ('MATH', 'Mathematics'), ('EVS', 'Environmental Studies'),
    ('SCI', 'Science'), ('SST', 'Social Science'), ('COMP', 'Computer Science'),
    ('PE', 'Physical Education'), ('ART', 'Art & Craft'),
]
TIMETABLE_PATTERN = ['ENG', 'MATH', 'HIN', 'SCI', 'SST', 'COMP', 'PE', 'ART']
POOL_FOR = {'ENG': 'ENG', 'MATH': 'MATH', 'HIN': 'HIN', 'SCI': 'SCI', 'EVS': 'SCI', 'SST': 'SST',
            'COMP': 'COMP', 'PE': 'PE', 'ART': 'PE'}

BOOKS = [
    ('Wings of Fire', 'A. P. J. Abdul Kalam', 'Biography'), ('Malgudi Days', 'R. K. Narayan', 'Fiction'),
    ('The Jungle Book', 'Rudyard Kipling', 'Fiction'), ('Panchatantra Stories', 'Vishnu Sharma', 'Children'),
    ('Swami and Friends', 'R. K. Narayan', 'Fiction'), ('Gitanjali', 'Rabindranath Tagore', 'Literature'),
    ('Discovery of India', 'Jawaharlal Nehru', 'History'), ('Ignited Minds', 'A. P. J. Abdul Kalam', 'Biography'),
    ('Autobiography of a Yogi', 'Paramahansa Yogananda', 'Biography'), ('Alice in Wonderland', 'Lewis Carroll', 'Fiction'),
    ('Treasure Island', 'Robert Louis Stevenson', 'Fiction'), ('Gulliver\'s Travels', 'Jonathan Swift', 'Fiction'),
    ('The Adventures of Tom Sawyer', 'Mark Twain', 'Fiction'), ('Heidi', 'Johanna Spyri', 'Children'),
    ('Charlie and the Chocolate Factory', 'Roald Dahl', 'Children'), ('Matilda', 'Roald Dahl', 'Children'),
    ('Tenali Raman Tales', 'Folk Tales', 'Children'), ('Akbar and Birbal', 'Folk Tales', 'Children'),
    ('A Brief History of Time', 'Stephen Hawking', 'Science'), ('Cosmos', 'Carl Sagan', 'Science'),
    ('The Story of Science', 'Joy Hakim', 'Science'), ('Fun with Chemistry', 'Ruchi Verma', 'Science'),
    ('My Experiments with Truth', 'M. K. Gandhi', 'Biography'), ('Long Walk to Freedom', 'Nelson Mandela', 'Biography'),
    ('The Diary of a Young Girl', 'Anne Frank', 'Biography'), ('India After Gandhi', 'Ramachandra Guha', 'History'),
    ('Ancient India', 'R. S. Sharma', 'History'), ('Our Past', 'NCERT', 'History'),
    ('Mathematics Magic', 'Shakuntala Devi', 'Mathematics'), ('Puzzles to Puzzle You', 'Shakuntala Devi', 'Mathematics'),
    ('The Man Who Knew Infinity', 'Robert Kanigel', 'Mathematics'), ('Vedic Mathematics', 'Bharati Krishna Tirthaji', 'Mathematics'),
    ('Oxford Student Dictionary', 'Oxford', 'Reference'), ('Atlas of the World', 'National Geographic', 'Reference'),
    ('Concise Encyclopedia', 'DK Publishing', 'Reference'), ('Godaan', 'Premchand', 'Literature'),
    ('Idgah and Other Stories', 'Premchand', 'Literature'), ('Madhushala', 'Harivansh Rai Bachchan', 'Literature'),
    ('The Room on the Roof', 'Ruskin Bond', 'Fiction'), ('Hanuman Chalisa Illustrated', 'Folk Tales', 'Children'),
]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _aware(d, t=time(9, 0)):
    return timezone.make_aware(datetime.combine(d, t))


def _hm(minutes):
    return time(minutes // 60, minutes % 60)


def _slug(text):
    return re.sub(r'[^a-z0-9]+', '', text.lower())


def _working_days_back(today, n):
    """The last `n` Mon-Sat days up to and including today."""
    days, d = [], today
    while len(days) < n:
        if d.weekday() != 6:
            days.append(d)
        d -= timedelta(days=1)
    return sorted(days)


def _academic_year_bounds(today):
    start_year = today.year if today.month >= 4 else today.year - 1
    return date(start_year, 4, 1), date(start_year + 1, 3, 31)


def _letter(pct, scale):
    for grade, lo, hi in scale:
        if lo <= pct <= hi:
            return grade
    return 'E'


GRADE_SCALE = [  # CBSE-style 8 point scale
    ('A1', Decimal('91'), Decimal('100')), ('A2', Decimal('81'), Decimal('90.99')),
    ('B1', Decimal('71'), Decimal('80.99')), ('B2', Decimal('61'), Decimal('70.99')),
    ('C1', Decimal('51'), Decimal('60.99')), ('C2', Decimal('41'), Decimal('50.99')),
    ('D', Decimal('33'), Decimal('40.99')), ('E', Decimal('0'), Decimal('32.99')),
]


def _make_user(username, first, last, email=None):
    return User(username=username, first_name=first, last_name=last,
                email=email or f'{username}@{STAFF_EMAIL_DOMAIN}', password=make_password(None),
                is_active=True)


# ---------------------------------------------------------------------------
# wipe
# ---------------------------------------------------------------------------
@suspend_audit
def wipe_demo_data(organization, keep_usernames=()):
    """
    Delete every record that belongs to `organization` (and ONLY it), keeping the
    organization, its School and Subscription, and the users named in
    `keep_usernames` (the four role logins, so issued tokens stay valid).
    """
    from django.apps import apps
    from tenants.models import Organization, School, Subscription
    from accounts.models import UserProfile

    skip = {School, Subscription, UserProfile, Organization}
    targets = []
    for rel in Organization._meta.related_objects:
        model = rel.related_model
        if model in skip or not rel.one_to_many and not rel.one_to_one:
            continue
        targets.append((model, rel.field.name))
    # students/parents/academic years first so cascades do the heavy lifting
    order = {'AcademicYear': 0, 'Student': 1, 'Parent': 2}
    targets.sort(key=lambda t: order.get(t[0].__name__, 5))

    pending = targets
    for _ in range(5):
        retry = []
        for model, field in pending:
            manager = getattr(model, 'all_objects', None) or model._base_manager
            try:
                manager.filter(**{field: organization}).delete()
            except (ProtectedError, RestrictedError):
                retry.append((model, field))
        pending = retry
        if not pending:
            break

    stale = User.objects.filter(profile__organization=organization).exclude(username__in=keep_usernames)
    stale.delete()
    # Org-less rows that hang off org data (global request types are NOT touched).
    apps.get_model('workflows', 'Request').objects.filter(organization=organization).delete()


# ---------------------------------------------------------------------------
# seed
# ---------------------------------------------------------------------------
@suspend_audit
def seed_demo_school(organization, principal_user, role_users):
    """
    Seed everything. `principal_user` is the existing principal User;
    `role_users` maps 'teacher' / 'parent' / 'student' to existing (or None) Users
    that get linked to records here. Runs in one transaction. Returns a dict of
    counts. NOT idempotent by itself: callers use tenants.demo.ensure_demo_seeded
    which wipes first when the school is only partially seeded.
    """
    with transaction.atomic():
        return _Seeder(organization, principal_user, role_users).run()


class _Seeder:
    def __init__(self, org, principal_user, role_users):
        self.org = org
        self.principal_user = principal_user
        self.role_users = role_users
        self.rng = random.Random(RNG_SEED)
        self.today = timezone.localdate()
        self.now = timezone.now()
        self.counts = {}

    # -- orchestration -----------------------------------------------------
    def run(self):
        self.school = self.org.school
        self._school_profile()
        self._academics()
        self._staff()
        self._students()
        self._timetable()
        self._teacher_assignments()
        self._attendance()
        self._fees()
        self._exams()
        self._communications()
        self._hr_leave()
        self._workflow()
        self._id_cards()
        self._library()
        self._transport()
        return self.counts

    def _count(self, key, n):
        self.counts[key] = self.counts.get(key, 0) + n

    # -- 0. school profile ------------------------------------------------
    def _school_profile(self):
        from tenants.models import School
        School.objects.filter(pk=self.school.pk).update(
            city='Pune', state='Maharashtra', postal_code='000000', address_line1='123 Sample Street',
            phone='+91-00000-00000', email='office@demo-academy.example.com')

    # -- 1. academics skeleton --------------------------------------------
    def _academics(self):
        from academics.models import (AcademicYear, Grade, GradeType, Section, SchoolSettings, Subject,
                                      AttendanceSession, AttendanceSettings)
        org, today = self.org, self.today
        start, end = _academic_year_bounds(today)
        self.ay = AcademicYear.objects.create(
            organization=org, name=f'{start.year}-{str(end.year)[2:]}', start_date=start, end_date=end,
            status='active', is_current=True)
        SchoolSettings.objects.create(
            organization=org, school_name='Demo Academy', school_short_name='DA', email='office@demo-academy.example.com',
            phone='+91-00000-00000', address='123 Sample Street, Pune, Maharashtra',
            admission_number_prefix='DA', current_academic_year=self.ay)
        AttendanceSettings.objects.create(organization=org, notify_parents_on_absent=False, mode='daily')
        self.session = AttendanceSession.objects.create(
            organization=org, name='Full Day', code='full_day', start_time=time(8, 0), end_time=time(14, 20))

        self.subjects = {}
        for code, name in SUBJECTS:
            self.subjects[code] = Subject(organization=org, code=code, name=name)
        Subject.objects.bulk_create(self.subjects.values())

        gts = {}
        for n in range(1, 11):
            category = 'primary' if n <= 5 else 'middle' if n <= 8 else 'secondary'
            gts[n] = GradeType(organization=org, number=n, name=f'Class {n}', short_name=str(n),
                               category=category, display_order=n)
        GradeType.objects.bulk_create(gts.values())
        self.grades = {n: Grade(grade_type=gts[n], number=n, name=f'Class {n}', academic_year=self.ay,
                                display_order=n) for n in range(1, 11)}
        Grade.objects.bulk_create(self.grades.values())

        through = Grade.subjects.through
        links = []
        for n, grade in self.grades.items():
            codes = ['ENG', 'HIN', 'MATH', 'EVS', 'COMP', 'PE', 'ART'] if n <= 5 else \
                    ['ENG', 'HIN', 'MATH', 'SCI', 'SST', 'COMP', 'PE', 'ART']
            for c in codes:
                links.append(through(grade_id=grade.pk, subject_id=self.subjects[c].pk))
        through.objects.bulk_create(links)

        self.sections = []   # ordered by grade then name
        for n in range(1, 11):
            for name in ('A', 'B'):
                self.sections.append(Section(
                    grade=self.grades[n], name=name, academic_year=self.ay,
                    room_number=f'{n}{"01" if name == "A" else "02"}', is_default=(name == 'A')))
        Section.objects.bulk_create(self.sections)
        self._count('grades', 10)
        self._count('sections', len(self.sections))

        # holidays
        from hr.models import Holiday
        Holiday.objects.bulk_create([
            Holiday(organization=org, name='Annual Day', date=today + timedelta(days=9),
                    holiday_type='school', year=(today + timedelta(days=9)).year),
            Holiday(organization=org, name='Winter Break begins', date=today + timedelta(days=16),
                    holiday_type='vacation', year=(today + timedelta(days=16)).year),
            Holiday(organization=org, name='Founders Day', date=today + timedelta(days=30),
                    holiday_type='school', year=(today + timedelta(days=30)).year),
        ])

    # -- 2. staff ---------------------------------------------------------
    def _staff(self):
        from accounts.models import UserProfile
        from hr.models import Department, Designation, EmployeeProfile
        org = self.org
        deps = {n: Department(organization=org, name=n, code=n[:4].upper(),
                              department_type='academic' if n == 'Academics' else 'administrative')
                for n in ['Academics', 'Administration', 'Finance', 'Library', 'Transport']}
        Department.objects.bulk_create(deps.values())
        desig_names = [('Principal', 'management', 1, True), ('Senior Teacher', 'teaching', 3, False),
                       ('Teacher', 'teaching', 4, False), ('Accountant', 'non_teaching', 5, False),
                       ('Librarian', 'non_teaching', 5, False), ('Office Administrator', 'administrative', 5, False),
                       ('Transport Coordinator', 'non_teaching', 5, False), ('Receptionist', 'non_teaching', 6, False)]
        desigs = {n: Designation(organization=org, name=n, code=_slug(n)[:10].upper(), category=c,
                                 level=lv, can_approve_leave=ap) for n, c, lv, ap in desig_names}
        Designation.objects.bulk_create(desigs.values())

        # users (the demo teacher is a pre-existing login)
        self.teacher_users, users_new = [], []
        demo_teacher = self.role_users.get('teacher')
        for i, (first, last, group) in enumerate(TEACHERS):
            if i == 0 and demo_teacher is not None:
                demo_teacher.first_name, demo_teacher.last_name = first, last
                demo_teacher.save(update_fields=['first_name', 'last_name'])
                self.teacher_users.append(demo_teacher)
            else:
                u = _make_user(f'demo_staff_{i + 1:02d}', first, last,
                               f'{_slug(first)}.{_slug(last)}@{STAFF_EMAIL_DOMAIN}')
                users_new.append(u)
                self.teacher_users.append(u)
        self.support_users = []
        for i, (first, last, _d, _dep) in enumerate(NON_TEACHING):
            u = _make_user(f'demo_staff_{len(TEACHERS) + i + 1:02d}', first, last,
                           f'{_slug(first)}.{_slug(last)}@{STAFF_EMAIL_DOMAIN}')
            users_new.append(u)
            self.support_users.append(u)
        User.objects.bulk_create(users_new)
        by_name = {u.username: u for u in User.objects.filter(username__in=[u.username for u in users_new])}
        self.teacher_users = [by_name.get(u.username, u) for u in self.teacher_users]
        self.support_users = [by_name[u.username] for u in self.support_users]

        profiles = []
        for i, u in enumerate(self.teacher_users):
            if i == 0 and u == demo_teacher:
                continue
            profiles.append(UserProfile(
                user=u, role='school_staff', organization=org, is_demo=True, phone=FAKE_PHONE.format(20000 + i),
                employee_id=f'EMP{i + 2:03d}', department='Academics', designation='Teacher',
                gender='female' if TEACHERS[i][0] in ('Meera', 'Kavita', 'Anita', 'Shalini', 'Suman', 'Poonam',
                                                      'Farah', 'Lakshmi', 'Rekha', 'Tara', 'Nandini') else 'male'))
        for i, u in enumerate(self.support_users):
            profiles.append(UserProfile(user=u, role='school_staff', organization=org, is_demo=True,
                                        phone=FAKE_PHONE.format(21000 + i), employee_id=f'EMP{len(TEACHERS) + i + 2:03d}',
                                        department=NON_TEACHING[i][3], designation=NON_TEACHING[i][2]))
        for p in profiles:
            p._skip_student_signal = True
            p._skip_parent_signal = True
        UserProfile.objects.bulk_create(profiles)
        self.profile_of = {p.user_id: p for p in UserProfile.objects.filter(
            user__in=self.teacher_users + self.support_users + [self.principal_user])}
        self.principal_profile = self.profile_of[self.principal_user.pk]
        self.teacher_profiles = [self.profile_of[u.pk] for u in self.teacher_users]
        UserProfile.objects.filter(pk=self.teacher_profiles[0].pk).update(
            employee_id='EMP002', department='Academics', designation='Senior Teacher', is_demo=True)

        # employee records
        emps = []
        joining = self.today - timedelta(days=365 * 6)
        principal_emp = EmployeeProfile(
            organization=org, user=self.principal_user, department=deps['Administration'],
            designation=desigs['Principal'], employee_code='EMP001', joining_date=joining - timedelta(days=900),
            is_department_head=True)
        emps.append(principal_emp)
        self.teacher_emps = []
        for i, u in enumerate(self.teacher_users):
            e = EmployeeProfile(
                organization=org, user=u, department=deps['Academics'],
                designation=desigs['Senior Teacher' if i < 6 else 'Teacher'],
                employee_code=f'EMP{i + 2:03d}', joining_date=joining + timedelta(days=self.rng.randint(0, 1800)),
                reports_to=principal_emp)
            emps.append(e)
            self.teacher_emps.append(e)
        self.support_emps = []
        for i, u in enumerate(self.support_users):
            e = EmployeeProfile(
                organization=org, user=u, department=deps[NON_TEACHING[i][3]],
                designation=desigs[NON_TEACHING[i][2]], employee_code=f'EMP{len(TEACHERS) + i + 2:03d}',
                joining_date=joining + timedelta(days=self.rng.randint(0, 1800)), reports_to=principal_emp)
            emps.append(e)
            self.support_emps.append(e)
        # reports_to needs a saved principal row first (FK value is read at bulk time)
        principal_emp.save()
        for e in emps[1:]:
            e.reports_to = principal_emp
        EmployeeProfile.objects.bulk_create(emps[1:])
        self.principal_emp = principal_emp
        self.all_emps = emps
        self._count('staff', len(emps))

        # staff attendance: last 10 working days (one teacher on leave today, set later)
        self.days = _working_days_back(self.today, 10)

    # -- 3. students, parents ---------------------------------------------
    def _students(self):
        from accounts.models import UserProfile
        from academics.models import Student, Parent, StudentParent, StudentEnrollment
        org, rng, today = self.org, self.rng, self.today

        used = set()

        def pick_name(gender):
            while True:
                n = (rng.choice(MALE_NAMES if gender == 'male' else FEMALE_NAMES), rng.choice(SURNAMES))
                if n not in used:
                    used.add(n)
                    return n

        recs = []   # dicts
        for sidx, section in enumerate(self.sections):
            grade_no = section.grade.number
            for k in range(20):
                gender = 'male' if k % 2 == 0 else 'female'
                recs.append({'section': section, 'sidx': sidx, 'grade': grade_no, 'k': k, 'gender': gender})
        # demo-specific pins
        def find(grade_no, sec_name, k):
            return next(r for r in recs if r['grade'] == grade_no and r['section'].name == sec_name and r['k'] == k)
        child_small = find(4, 'B', 2)    # female, class 4-B
        child_big = find(8, 'A', 4)      # male, class 8-A
        demo_student_rec = find(9, 'A', 2)   # male
        pinned = {id(child_small): ('Anaya', 'Mehta'), id(child_big): ('Aarav', 'Mehta'),
                  id(demo_student_rec): ('Ishaan', 'Verma')}
        for r in recs:
            r['name'] = pinned.get(id(r)) or pick_name(r['gender'])
            used.add(r['name'])
        # siblings: ~12% of students share a parent with a child 2-3 grades apart
        families = {id(r): None for r in recs}
        fam_list = []   # list of lists of recs
        pair_pool = [r for r in recs if r['grade'] <= 7 and r not in (child_small, child_big, demo_student_rec)]
        rng.shuffle(pair_pool)
        taken = set()
        fam_list.append([child_small, child_big])
        taken.update([id(child_small), id(child_big)])
        pairs = 0
        for a in pair_pool:
            if pairs >= 45:
                break
            if id(a) in taken:
                continue
            cands = [b for b in recs if b['grade'] in (a['grade'] + 2, a['grade'] + 3)
                     and id(b) not in taken and b is not demo_student_rec]
            if not cands:
                continue
            b = rng.choice(cands)
            b['name'] = (b['name'][0], a['name'][1])
            taken.update([id(a), id(b)])
            fam_list.append([a, b])
            pairs += 1
        for r in recs:
            if id(r) not in taken:
                fam_list.append([r])
        rng.shuffle(fam_list)
        fam_list.sort(key=lambda f: 0 if f[0] is child_small else 1)  # demo family first

        # admission dates: newest 20 = a recent intake into Class 1 / 5 / 6
        newest = [r for r in recs if r['grade'] == 1][:12] + [r for r in recs if r['grade'] == 6][:8]
        newest_ids = {id(r) for r in newest}
        ay_start = self.ay.start_date

        # roll numbers: alphabetical within section
        by_sec = defaultdict(list)
        for r in recs:
            by_sec[r['sidx']].append(r)
        for lst in by_sec.values():
            for i, r in enumerate(sorted(lst, key=lambda x: x['name'])):
                r['roll'] = i + 1

        # users: demo student + 11 more library members
        member_pool = [r for r in recs if r['grade'] >= 6 and r is not demo_student_rec]
        rng.shuffle(member_pool)
        members = [demo_student_rec] + member_pool[:11]
        new_users = []
        demo_student_user = self.role_users.get('student')
        for r in members:
            if r is demo_student_rec and demo_student_user is not None:
                demo_student_user.first_name, demo_student_user.last_name = r['name']
                demo_student_user.save(update_fields=['first_name', 'last_name'])
                r['user'] = demo_student_user
            else:
                r['user'] = _make_user(f'demo_student_{r["grade"]}{r["section"].name.lower()}{r["roll"]:02d}',
                                       r['name'][0], r['name'][1])
                new_users.append(r['user'])
        User.objects.bulk_create(new_users)
        fetched = {u.username: u for u in User.objects.filter(username__in=[u.username for u in new_users])}
        sprofiles = []
        for r in members:
            if r['user'].pk is None or r['user'].username in fetched:
                r['user'] = fetched.get(r['user'].username, r['user'])
            if r['user'] != demo_student_user:
                p = UserProfile(user=r['user'], role='student', organization=org, is_demo=True,
                                admission_no=f'DA-{recs.index(r) + 1:04d}', roll_no=str(r['roll']))
                p._skip_student_signal = True
                p._skip_parent_signal = True
                sprofiles.append(p)
        UserProfile.objects.bulk_create(sprofiles)
        sprofile_of = {p.user_id: p for p in UserProfile.objects.filter(user__in=[r['user'] for r in members])}
        UserProfile.objects.filter(pk=sprofile_of[members[0]['user'].pk].pk).update(
            admission_no=f'DA-{recs.index(demo_student_rec) + 1:04d}', roll_no=str(demo_student_rec['roll']),
            is_demo=True)

        students = []
        for n, r in enumerate(recs):
            first, last = r['name']
            age = r['grade'] + 5
            dob = date(self.today.year - age, rng.randint(1, 12), rng.randint(1, 28))
            if id(r) in newest_ids:
                adm = today - timedelta(days=rng.randint(2, 28))
            else:
                adm = date(max(self.today.year - 1 - r['grade'] // 3, 2016), 4, rng.randint(1, 15))
            s = Student(
                organization=org, current_section=r['section'], academic_year=self.ay,
                user_profile=sprofile_of[r['user'].pk] if 'user' in r else None,
                admission_number=f'DA-{n + 1:04d}', roll_number=f'{r["grade"]}{r["section"].name}{r["roll"]:02d}',
                first_name=first, last_name=last, date_of_birth=dob, gender=r['gender'],
                address_line1=f'Flat {rng.randint(1, 60)}, Sample Residency', city='Pune', state='Maharashtra',
                postal_code='000000', admission_date=adm,
                blood_group=rng.choice(['A+', 'B+', 'O+', 'AB+', 'O-', 'B-', 'A-']))
            r['student'] = s
            students.append(s)
        Student.objects.bulk_create(students)
        self.students = students
        self.recs = recs
        self.newest_students = [r['student'] for r in newest]
        self.demo_student = demo_student_rec['student']
        self.demo_children = [child_small['student'], child_big['student']]
        self.member_students = [r['student'] for r in members]
        self.student_users = {r['student'].pk: r['user'] for r in members}
        self.student_section = {r['student'].pk: r['section'] for r in recs}
        self.student_grade = {r['student'].pk: r['grade'] for r in recs}
        self._count('students', len(students))

        StudentEnrollment.objects.bulk_create([
            StudentEnrollment(student=r['student'], grade=r['section'].grade, section=r['section'],
                              academic_year=self.ay, roll_number=str(r['roll']), enrolled_date=r['student'].admission_date,
                              is_current=True, status='active') for r in recs])

        # parents
        parents, links = [], []
        demo_parent_user = self.role_users.get('parent')
        demo_parent_profile = None
        if demo_parent_user is not None:
            demo_parent_user.first_name, demo_parent_user.last_name = 'Rohit', 'Mehta'
            demo_parent_user.save(update_fields=['first_name', 'last_name'])
            demo_parent_profile = UserProfile.objects.filter(user=demo_parent_user).first()
        pn = 10000
        for fi, fam in enumerate(fam_list):
            last = fam[0]['name'][1]
            relation = 'father' if fi % 3 else 'mother'
            first = rng.choice(FATHER_NAMES if relation == 'father' else MOTHER_NAMES)
            pn += 1
            prof = None
            email = f'{_slug(first)}.{_slug(last)}{pn}@{STAFF_EMAIL_DOMAIN}'
            if fi == 0:
                relation, first, email = 'father', 'Rohit', 'demo_parent@example.com'
                prof = demo_parent_profile
            p = Parent(organization=org, user_profile=prof, first_name=first, last_name=last, relation=relation,
                       email=email, phone=FAKE_PHONE.format(pn), occupation=rng.choice(OCCUPATIONS),
                       address_line1=fam[0]['student'].address_line1, city='Pune', state='Maharashtra',
                       postal_code='000000', is_primary_contact=True)
            parents.append(p)
            links.extend(StudentParent(student=r['student'], parent=p, is_primary=True) for r in fam)
            if fi != 0 and rng.random() < 0.35:   # second guardian
                rel2 = 'mother' if relation == 'father' else 'father'
                first2 = rng.choice(MOTHER_NAMES if rel2 == 'mother' else FATHER_NAMES)
                pn += 1
                p2 = Parent(organization=org, first_name=first2, last_name=last, relation=rel2,
                            email=f'{_slug(first2)}.{_slug(last)}{pn}@{STAFF_EMAIL_DOMAIN}',
                            phone=FAKE_PHONE.format(pn), occupation=rng.choice(OCCUPATIONS),
                            address_line1=fam[0]['student'].address_line1, city='Pune', state='Maharashtra',
                            postal_code='000000', is_primary_contact=False)
                parents.append(p2)
                links.extend(StudentParent(student=r['student'], parent=p2, is_primary=False) for r in fam)
        Parent.objects.bulk_create(parents)
        StudentParent.objects.bulk_create(links)
        self.parents = parents
        self.families = [[r['student'] for r in fam] for fam in fam_list]
        self.parent_of_student = {}
        for link in links:
            if link.is_primary:
                self.parent_of_student[link.student.pk] = link.parent
        self._count('parents', len(parents))
        self._count('sibling_families', sum(1 for f in fam_list if len(f) > 1))

    # -- 4. timetable -----------------------------------------------------
    def _timetable(self):
        from timetable.models import Period, TimetableTemplate, TimetableEntry, SubstitutionEntry
        from hr.models import StaffAttendance
        org, rng, today = self.org, self.rng, self.today
        spec = [('Period 1', time(8, 0), time(8, 40), 'regular'), ('Period 2', time(8, 40), time(9, 20), 'regular'),
                ('Period 3', time(9, 20), time(10, 0), 'regular'), ('Short Break', time(10, 0), time(10, 20), 'break'),
                ('Period 4', time(10, 20), time(11, 0), 'regular'), ('Period 5', time(11, 0), time(11, 40), 'regular'),
                ('Period 6', time(11, 40), time(12, 20), 'regular'), ('Lunch', time(12, 20), time(13, 0), 'lunch'),
                ('Period 7', time(13, 0), time(13, 40), 'regular'), ('Period 8', time(13, 40), time(14, 20), 'regular')]
        periods = [Period(organization=org, name=n, start_time=a, end_time=b, period_type=t, display_order=i)
                   for i, (n, a, b, t) in enumerate(spec)]
        Period.objects.bulk_create(periods)
        regular = [p for p in periods if p.period_type == 'regular']
        template = TimetableTemplate.objects.create(name='Regular Timetable', academic_year=self.ay, is_default=True)

        pools = defaultdict(list)
        for i, (_f, _l, group) in enumerate(TEACHERS):
            pools[group].append(i)
        load = Counter()
        entries, self.entry_info = [], {}   # (sec_idx, day, p_idx) -> (entry, teacher_idx, subj)
        for d in range(6):
            for pi, period in enumerate(regular):
                busy = set()
                for si, section in enumerate(self.sections):
                    code = TIMETABLE_PATTERN[(pi + d + si) % 8]
                    if section.grade.number <= 5:
                        code = {'SCI': 'EVS', 'SST': 'ENG'}.get(code, code)
                    pool = pools[POOL_FOR[code]]
                    free = sorted([t for t in pool if t not in busy], key=lambda t: load[t])
                    if not free and code not in ('PE', 'ART'):
                        free = sorted([t for t in range(len(TEACHERS))
                                       if t not in busy and TEACHERS[t][2] != 'PE'], key=lambda t: load[t])
                    teacher_idx = free[0] if free else None
                    if teacher_idx is not None:
                        busy.add(teacher_idx)
                        load[teacher_idx] += 1
                    e = TimetableEntry(template=template, section=section, subject=self.subjects[code],
                                       teacher=self.teacher_emps[teacher_idx] if teacher_idx is not None else None,
                                       period=period, day_of_week=d, room=section.room_number)
                    entries.append(e)
                    self.entry_info[(si, d, pi)] = (e, teacher_idx, code)
        TimetableEntry.objects.bulk_create(entries)
        self.timetable_entries = entries
        self.regular_periods = regular
        self._count('timetable_entries', len(entries))
        self._count('periods', len(periods))

        # one absent teacher today: substitutions for their periods
        absent_idx = 4 + 1   # second English teacher (not the demo teacher)
        self.absent_idx = absent_idx
        sub_day = today if today.weekday() != 6 else today + timedelta(days=1)
        wd = sub_day.weekday()
        busy_by_period = defaultdict(set)
        for (si, d, pi), (_e, t, _c) in self.entry_info.items():
            if d == wd and t is not None:
                busy_by_period[pi].add(t)
        subs, sub_load = [], Counter()
        for (si, d, pi), (entry, t, code) in sorted(self.entry_info.items()):
            if d != wd or t != absent_idx:
                continue
            free = [x for x in range(len(TEACHERS)) if x not in busy_by_period[pi] and x != absent_idx
                    and TEACHERS[x][2] != 'PE']
            same = [x for x in free if TEACHERS[x][2] == TEACHERS[absent_idx][2]]
            choice = sorted(same or free, key=lambda x: (sub_load[x], load[x]))[0]
            sub_load[choice] += 1
            busy_by_period[pi].add(choice)
            subs.append(SubstitutionEntry(
                original_entry=entry, substitute_teacher=self.teacher_emps[choice], date=sub_day,
                reason='Class teacher on sick leave', status='approved' if len(subs) % 3 else 'pending',
                created_by=self.principal_profile,
                approved_by=self.principal_profile if len(subs) % 3 else None,
                approved_at=self.now if len(subs) % 3 else None))
        SubstitutionEntry.objects.bulk_create(subs)
        self._count('substitutions', len(subs))

        # staff attendance (10 days) - the absent teacher is on leave today
        rows = []
        for e_idx, emp in enumerate(self.all_emps):
            for day in self.days:
                is_absent_today = emp is self.teacher_emps[absent_idx] and day == sub_day
                if is_absent_today:
                    rows.append(StaffAttendance(employee=emp, date=day, status='on_leave', notes='Sick leave'))
                    continue
                if rng.random() < 0.03:
                    rows.append(StaffAttendance(employee=emp, date=day, status='absent'))
                    continue
                cin = _aware(day, time(7, rng.randint(25, 55)))
                cout = _aware(day, time(14, rng.randint(30, 59))) if day != today else None
                rows.append(StaffAttendance(
                    employee=emp, date=day, status='checked_in' if cout is None else 'checked_out',
                    check_in_time=cin, check_out_time=cout,
                    hours_worked=None if cout is None else Decimal('7.00') + Decimal(rng.randint(0, 80)) / 100))
        StaffAttendance.objects.bulk_create(rows)
        self._count('staff_attendance', len(rows))

    # -- 5. class teachers + subject teachers -----------------------------
    def _teacher_assignments(self):
        from academics.models import ClassTeacher, SubjectTeacher, Course, Section
        n = len(self.sections)
        shift = 10   # Class 6-A is taught by the demo teacher (teacher index 0)
        cts = []
        for si, section in enumerate(self.sections):
            profile = self.teacher_profiles[(si - shift) % len(self.teacher_profiles)]
            section.class_teacher = profile
            cts.append(ClassTeacher(section=section, teacher=profile, academic_year=self.ay, is_primary=True,
                                    assigned_by=self.principal_profile))
        Section.objects.bulk_update(self.sections, ['class_teacher'])
        ClassTeacher.objects.bulk_create(cts)

        votes = defaultdict(Counter)
        periods = Counter()
        for (si, d, pi), (_e, t, code) in self.entry_info.items():
            periods[(si, code)] += 1
            if t is not None:
                votes[(si, code)][t] += 1
        pe_idx = [i for i, t in enumerate(TEACHERS) if t[2] == 'PE']
        sts, courses = [], []
        for (si, code), cnt in sorted(periods.items()):
            tidx = votes[(si, code)].most_common(1)[0][0] if votes[(si, code)] else pe_idx[si % len(pe_idx)]
            profile = self.teacher_profiles[tidx]
            sts.append(SubjectTeacher(section=self.sections[si], subject=self.subjects[code], teacher=profile,
                                      academic_year=self.ay, periods_per_week=cnt, assigned_by=self.principal_profile))
            courses.append(Course(section=self.sections[si], subject=self.subjects[code], teacher=profile,
                                  academic_year=self.ay))
        SubjectTeacher.objects.bulk_create(sts)
        Course.objects.bulk_create(courses)
        self.subject_teacher = {(s.section.pk, s.subject.code): s.teacher for s in sts}
        self._count('subject_teachers', len(sts))

        # a little homework so the teacher/student/parent views have content
        from academics.models import Homework
        hw = []
        titles = {'MATH': 'Practice set: chapter exercises', 'ENG': 'Write a short paragraph on your favourite festival',
                  'SCI': 'Draw and label the diagram from chapter notes', 'HIN': 'Poem recitation and meanings',
                  'SST': 'Map work: mark the given locations', 'EVS': 'Collect five leaves and note their shapes',
                  'COMP': 'Typing practice: 15 minutes'}
        for st in sts:
            if st.subject.code in titles and (st.section.grade.number in (4, 6, 8, 9)) and st.section.name == 'A':
                hw.append(Homework(section=st.section, subject=st.subject, teacher=st.teacher,
                                   academic_year=self.ay, title=titles[st.subject.code],
                                   description='Complete in your notebook and bring it to the next class.',
                                   assigned_date=self.today - timedelta(days=1),
                                   due_date=self.today + timedelta(days=3), priority='medium'))
        Homework.objects.bulk_create(hw)
        self._demo_student_homework(hw, sts)

    def _demo_student_homework(self, current_hw, sts):
        """Give the demo student (9-A) a believable assignment history: handed in on time, graded, pending."""
        from academics.models import Homework, HomeworkSubmission
        section = self.student_section[self.demo_student.pk]
        mine = [h for h in current_hw if h.section_id == section.pk]
        teachers = {st.subject.code: st for st in sts if st.section.pk == section.pk}
        past = []
        for i, (code, title) in enumerate([('MATH', 'Algebra worksheet 1'), ('ENG', 'Book review: one page'),
                                           ('SCI', 'Lab report: acids and bases'), ('HIN', 'Letter writing'),
                                           ('SST', 'Timeline of the freedom struggle'), ('MATH', 'Algebra worksheet 2')]):
            st = teachers.get(code)
            if st is None:
                continue
            past.append(Homework(section=section, subject=st.subject, teacher=st.teacher, academic_year=self.ay,
                                 title=title, description='Complete in your notebook and submit.',
                                 assigned_date=self.today - timedelta(days=24 - i * 3),
                                 due_date=self.today - timedelta(days=20 - i * 3), priority='medium'))
        Homework.objects.bulk_create(past)
        subs = []
        for i, hw in enumerate(past):
            graded = i % 2 == 0
            subs.append(HomeworkSubmission(
                homework=hw, student=self.demo_student, status='submitted',
                submitted_at=_aware(hw.due_date - timedelta(days=1), time(17, 30)),
                submission_text='Completed and handed in. Please check page numbers.',
                marks_obtained=Decimal(str(8 + i % 3)) if graded else None,
                max_marks=Decimal('10') if graded else None,
                teacher_feedback='Neat work, keep it up.' if graded else '',
                graded_at=_aware(hw.due_date + timedelta(days=1), time(11, 0)) if graded else None,
                graded_by=hw.teacher if graded else None))
        # of the current homework: one handed in (waiting for marks), one graded, the rest still pending
        for i, hw in enumerate(mine[:2]):
            graded = i == 1
            subs.append(HomeworkSubmission(
                homework=hw, student=self.demo_student, status='submitted',
                submitted_at=self.now - timedelta(hours=5 + i),
                submission_text='Done, please check.',
                marks_obtained=Decimal('9') if graded else None, max_marks=Decimal('10') if graded else None,
                teacher_feedback='Well explained.' if graded else '',
                graded_at=self.now - timedelta(hours=1) if graded else None,
                graded_by=hw.teacher if graded else None))
        HomeworkSubmission.objects.bulk_create(subs)

    # -- 6. attendance ----------------------------------------------------
    def _attendance(self):
        from academics.models import Attendance
        rng = self.rng
        chronic = set(s.pk for s in rng.sample(self.students, 10))
        rows = []
        for s in self.students:
            section = self.student_section[s.pk]
            base_absent = 0.35 if s.pk in chronic else 0.05
            for day in self.days:
                x = rng.random()
                if s is self.demo_student:
                    x = 0.5    # always present: the student portal shows real attendance achievements
                elif s in self.demo_children:
                    x = 0.5 if rng.random() > 0.08 else 0.0
                if x < base_absent:
                    status, remarks = ('excused', 'Medical leave') if rng.random() < 0.2 else ('absent', '')
                elif x < base_absent + 0.03:
                    status, remarks = 'late', 'Arrived after assembly'
                else:
                    status, remarks = 'present', ''
                rows.append(Attendance(student=s, section=section, academic_year=self.ay, session=self.session,
                                       date=day, status=status, remarks=remarks,
                                       marked_by=section.class_teacher))
        Attendance.objects.bulk_create(rows, batch_size=500)
        self._count('attendance', len(rows))

    # -- 7. fees ----------------------------------------------------------
    def _fees(self):
        from fees.models import FeeType, FeeStructure, StudentFee, FeePayment, FeeReminderSettings
        org, rng, today = self.org, self.rng, self.today
        types = {
            'TUI': FeeType(organization=org, name='Tuition Fee', code='TUI', frequency='quarterly'),
            'ANN': FeeType(organization=org, name='Annual Charges', code='ANN', frequency='yearly'),
            'LAB': FeeType(organization=org, name='Computer Lab & Activity', code='LAB', frequency='yearly'),
        }
        FeeType.objects.bulk_create(types.values())
        structs = {}
        due_for = {'TUI': today - timedelta(days=30), 'ANN': today - timedelta(days=45), 'LAB': today + timedelta(days=20)}
        for n, grade in self.grades.items():
            amounts = {'TUI': Decimal(6000 + 500 * n), 'ANN': Decimal(3500 + 100 * n), 'LAB': Decimal(1200 + 50 * n)}
            for code, ftype in types.items():
                structs[(n, code)] = FeeStructure(
                    fee_type=ftype, academic_year=self.ay, grade=grade, amount=amounts[code],
                    due_day=due_for[code].day, frequency='quarterly' if code == 'TUI' else 'yearly',
                    late_fee_type='daily_fixed', grace_days=5, late_fee_per_day=Decimal('10.00'),
                    max_late_fee=Decimal('500.00'))
        FeeStructure.objects.bulk_create(structs.values())
        FeeReminderSettings.objects.create(
            organization=org, enabled=True, days_before_due=[7, 3, 0], overdue_every_days=7,
            max_overdue_reminders=4, send_sms=True, send_email=False)

        ids = [s.pk for s in self.students]
        shuffled = ids[:]
        rng.shuffle(shuffled)
        n_overdue, n_partial = int(len(ids) * 0.15), int(len(ids) * 0.15)
        overdue = set(shuffled[:n_overdue])
        partial = set(shuffled[n_overdue:n_overdue + n_partial])
        kid_big, kid_small = self.demo_children[1], self.demo_children[0]
        overdue.discard(kid_big.pk); partial.discard(kid_small.pk)
        partial.add(kid_big.pk)
        overdue.add(kid_small.pk)
        partial -= overdue
        late_payers = set(shuffled[n_overdue + n_partial:n_overdue + n_partial + 12])
        methods = ['upi', 'upi', 'cash', 'online', 'bank_transfer', 'cheque', 'card']
        sfs, pays = [], []
        receipt = 0
        for s in self.students:
            n = self.student_grade[s.pk]
            for code in ('TUI', 'ANN', 'LAB'):
                st = structs[(n, code)]
                amount, due = st.amount, due_for[code]
                fee = StudentFee(student=s, fee_structure=st, academic_year=self.ay, amount=amount,
                                 discount=Decimal('0.00'), final_amount=amount, due_date=due)
                if code == 'LAB':
                    fee.status, fee.balance = 'pending', amount
                    sfs.append(fee)
                    continue
                pay_amount = None
                if s.pk in overdue and code == 'TUI':
                    fee.status, fee.balance = 'overdue', amount
                elif s.pk in partial and code == 'TUI':
                    pay_amount = (amount / 2).quantize(Decimal('1'))
                    fee.status, fee.paid_amount = 'partial', pay_amount
                    fee.balance = amount - pay_amount
                else:
                    late = Decimal('0.00')
                    pay_day = due - timedelta(days=rng.randint(1, 12))
                    if s.pk in late_payers and code == 'TUI':
                        pay_day, late = due + timedelta(days=22), Decimal('170.00')
                    fee.status, fee.paid_amount, fee.balance = 'paid', amount + late, Decimal('0.00')
                    fee.late_fee_charged = late
                    pay_amount = amount + late
                    fee._pay_day = pay_day
                if pay_amount is not None:
                    receipt += 1
                    pay_day = getattr(fee, '_pay_day', due - timedelta(days=rng.randint(0, 10)))
                    method = rng.choice(methods)
                    pays.append(FeePayment(
                        student_fee=fee, amount=pay_amount, payment_date=pay_day, payment_method=method,
                        receipt_number=f'RCPT-{self.today.year}-{receipt:05d}',
                        transaction_id=f'DEMO-{method.upper()}-{receipt:06d}' if method in ('upi', 'online', 'card') else '',
                        remarks='Collected at school office' if method == 'cash' else '',
                        created_by=self.principal_profile))
                sfs.append(fee)
        StudentFee.objects.bulk_create(sfs, batch_size=500)
        FeePayment.objects.bulk_create(pays, batch_size=500)
        # created_at is auto_now_add; line it up with the payment date so "collected this week" is believable
        for p in pays:
            p.created_at = _aware(p.payment_date, time(11, 0))
        FeePayment.objects.bulk_update(pays, ['created_at'], batch_size=500)
        self._count('student_fees', len(sfs))
        self._count('fee_payments', len(pays))
        self._count('fees_overdue_students', len(overdue))

    # -- 8. exams ---------------------------------------------------------
    def _exams(self):
        from academics.models import (ExamType, Exam, StudentMark, ExamResult, ResultShare, GradingScale, GradeRange)
        org, rng, today = self.org, self.rng, self.today
        scale = GradingScale.objects.create(organization=org, name='CBSE 8-point scale', is_default=True)
        GradeRange.objects.bulk_create([
            GradeRange(grading_scale=scale, grade=g, min_percentage=lo, max_percentage=hi,
                       grade_point=Decimal(max(1, 9 - i)), description='') for i, (g, lo, hi) in enumerate(GRADE_SCALE)])
        et = ExamType.objects.create(organization=org, name='Half Yearly Examination', code='HY',
                                     default_max_marks=Decimal('100'), weightage=Decimal('1'))
        exam_date = today - timedelta(days=21)
        published_at = _aware(today - timedelta(days=12), time(15, 0))
        # Class 8 (all sections) plus 9-A, whose results the demo student sees in the student portal
        sec_8 = [s for s in self.sections if s.grade.number == 8 or (s.grade.number == 9 and s.name == 'A')]
        codes = ['ENG', 'HIN', 'MATH', 'SCI', 'SST', 'COMP']
        exams, marks, results, shares = [], [], [], []
        for section in sec_8:
            pupils = [s for s in self.students if self.student_section[s.pk] is section]
            ability = {}
            weak = [s for s in pupils if s not in self.demo_children and s is not self.demo_student]
            at_risk = set(s.pk for s in rng.sample(weak, 3))
            weak_level = dict(zip(sorted(at_risk), (29, 36, 45)))
            for s in pupils:
                ability[s.pk] = rng.gauss(74, 12)
                if s.pk in at_risk:
                    ability[s.pk] = weak_level[s.pk] + rng.gauss(0, 2)
                if s in self.demo_children:
                    ability[s.pk] = 79
                if s is self.demo_student:
                    ability[s.pk] = 92
            sec_exams = {}
            for i, code in enumerate(codes):
                ex = Exam(exam_type=et, academic_year=self.ay, grade=None, section=section, subject=self.subjects[code],
                          name=f'Half Yearly - {self.subjects[code].name}', max_marks=Decimal('100'),
                          passing_marks=Decimal('33'), exam_date=exam_date + timedelta(days=i), is_published=True,
                          is_locked=True)
                exams.append(ex)
                sec_exams[code] = ex
            absent_pupil = rng.choice([s for s in pupils if s.pk not in at_risk and s is not self.demo_student])
            totals = {}
            for s in pupils:
                total = Decimal('0')
                max_total = Decimal('0')
                for code in codes:
                    teacher = self.subject_teacher.get((section.pk, code))
                    if s is absent_pupil and code == 'SCI':
                        marks.append(StudentMark(exam=sec_exams[code], student=s, is_absent=True, status='submitted',
                                                 entered_by=teacher, submitted_at=published_at))
                        continue
                    m = max(8, min(99, round(ability[s.pk] + rng.gauss(0, 8))))
                    pct = Decimal(m)
                    total += pct
                    max_total += Decimal('100')
                    marks.append(StudentMark(
                        exam=sec_exams[code], student=s, marks_obtained=Decimal(m), percentage=pct,
                        grade=_letter(pct, GRADE_SCALE), status='submitted', entered_by=teacher,
                        submitted_at=published_at))
                totals[s.pk] = (total, max_total)
            ranked = sorted(pupils, key=lambda s: totals[s.pk][0] / totals[s.pk][1], reverse=True)
            for rank, s in enumerate(ranked, start=1):
                total, mx = totals[s.pk]
                pct = (total / mx * 100).quantize(Decimal('0.01'))
                r = ExamResult(student=s, exam_type=et, academic_year=self.ay, section=section,
                               total_marks_obtained=total, total_max_marks=mx, percentage=pct,
                               grade=_letter(pct, GRADE_SCALE), rank=rank, is_published=True, published_at=published_at)
                results.append(r)
                shares.append(ResultShare(exam_result=r, student=s, shared_with_parents=True,
                                          shared_at=published_at, auto_shared=True))
        Exam.objects.bulk_create(exams)
        StudentMark.objects.bulk_create(marks, batch_size=500)
        ExamResult.objects.bulk_create(results)
        ResultShare.objects.bulk_create(shares)
        self._count('exams', len(exams))
        self._count('student_marks', len(marks))
        self._count('exam_results', len(results))

    # -- 9. communications -----------------------------------------------
    def _communications(self):
        from communications.models import Announcement, Circular, CircularAcknowledgment
        org, today, user = self.org, self.today, self.principal_user
        saturday = today + timedelta((5 - today.weekday()) % 7 or 7)
        Announcement.objects.bulk_create([
            Announcement(organization=org, title='Annual Day rehearsals begin',
                         content='Rehearsals for Annual Day start next week after school hours. Class teachers will share '
                                 'the item list with students. Please ensure children carry their costumes on the dress rehearsal day.',
                         announcement_type='event', priority='high', target_audience='all', is_published=True,
                         publish_date=self.now - timedelta(days=2), created_by=user),
            Announcement(organization=org, title='Half Yearly results are now published',
                         content='Results for Class 8 are available in the app. Parents can view marks, grades and class rank '
                                 'under the Results section. Meet the class teacher in case of any concern.',
                         announcement_type='academic', priority='medium', target_audience='parents', is_published=True,
                         publish_date=self.now - timedelta(days=11), created_by=user),
            Announcement(organization=org, title=f'Parent-Teacher Meeting on {saturday:%A, %d %B}',
                         content='The PTM for all classes will be held from 9:00 am to 12:30 pm. Report cards and fee '
                                 'statements will be shared at the meeting.',
                         announcement_type='general', priority='medium', target_audience='all', is_published=True,
                         publish_date=self.now - timedelta(days=1), expiry_date=self.now + timedelta(days=10),
                         created_by=user),
        ])
        c1 = Circular(organization=org, title='Revised school timings for the winter season',
                      content='From Monday, school will run from 8:00 am to 2:20 pm until further notice.',
                      circular_number=f'DA/{today.year}/001', category='administrative', target_audience='all',
                      pdf_attachment='', description='Timings', issue_date=today - timedelta(days=6), is_published=True,
                      publish_date=self.now - timedelta(days=6), created_by=user)
        c2 = Circular(organization=org, title='Submission of internal assessment marks',
                      content='All subject teachers must submit internal assessment marks by Friday. Please acknowledge '
                              'this circular after reading.',
                      circular_number=f'DA/{today.year}/002', category='academic', target_audience='staff',
                      pdf_attachment='', description='Staff action required', issue_date=today - timedelta(days=3),
                      expiry_date=today + timedelta(days=7), requires_acknowledgment=True, is_published=True,
                      publish_date=self.now - timedelta(days=3), created_by=user)
        Circular.objects.bulk_create([c1, c2])
        acks = [CircularAcknowledgment(organization=org, circular=c2, user=u, comments='',
                                       acknowledged_at=self.now - timedelta(hours=self.rng.randint(1, 60)))
                for i, u in enumerate(self.teacher_users[1:]) if i % 5 != 0 and i != 0][:12]
        CircularAcknowledgment.objects.bulk_create(acks)   # the demo teacher (index 0) has NOT acknowledged yet

    # -- 10. leave --------------------------------------------------------
    def _hr_leave(self):
        from hr.models import LeaveType, LeaveBalance, LeaveRequest
        org, today, rng = self.org, self.today, self.rng
        types = {c: LeaveType(organization=org, name=n, code=c, display_order=i, max_consecutive_days=mc)
                 for i, (c, n, mc) in enumerate([('CL', 'Casual Leave', 3), ('SL', 'Sick Leave', 7), ('EL', 'Earned Leave', 15)])}
        LeaveType.objects.bulk_create(types.values())
        quota = {'CL': 12, 'SL': 10, 'EL': 15}
        year = today.year
        balances = {}
        for emp in self.all_emps:
            for code, lt in types.items():
                balances[(emp.pk, code)] = LeaveBalance(
                    employee=emp, leave_type=lt, year=year, annual_quota=Decimal(quota[code]),
                    used=Decimal(rng.randint(0, 4)))
        reqs = []

        def req(emp, code, start, days, reason, status, approver=True):
            r = LeaveRequest(employee=emp, leave_type=types[code], start_date=start,
                             end_date=start + timedelta(days=max(0, int(days) - 1)), total_days=Decimal(days),
                             reason=reason, status=status, current_approver=self.principal_emp if status == 'pending' else None,
                             final_approver=self.principal_emp if status in ('approved', 'rejected') else None,
                             submitted_at=self.now - timedelta(days=rng.randint(1, 4)), submitted_by=emp.user)
            reqs.append(r)
            if status == 'pending':
                balances[(emp.pk, code)].pending += Decimal(days)
            return r
        t = self.teacher_emps
        req(t[0], 'CL', today + timedelta(days=12), 1, 'Family function out of town', 'pending')
        req(t[7], 'CL', today + timedelta(days=5), 2, 'Sister\'s wedding', 'pending')
        req(t[12], 'SL', today + timedelta(days=1), 3, 'Dental procedure, doctor has advised rest', 'pending')
        req(self.support_emps[0], 'EL', today + timedelta(days=20), 5, 'Annual family trip', 'pending')
        req(t[self.absent_idx], 'SL', today if today.weekday() != 6 else today + timedelta(days=1), 1,
            'Fever and cold', 'approved')
        req(t[3], 'CL', today - timedelta(days=15), 1, 'Personal work', 'approved')
        req(t[9], 'SL', today - timedelta(days=22), 2, 'Viral fever', 'rejected')
        LeaveBalance.objects.bulk_create(balances.values())
        LeaveRequest.objects.bulk_create(reqs)
        self._count('leave_requests_pending', sum(1 for r in reqs if r.status == 'pending'))

    # -- 11. TC workflow --------------------------------------------------
    def _workflow(self):
        from workflows.models import (ApprovalWorkflow, ApprovalStep, RequestType, Request, RequestApproval,
                                      RequestHistory)
        wf, _ = ApprovalWorkflow.objects.get_or_create(
            slug='tc-request-workflow',
            defaults={'name': 'TC Request Workflow', 'is_sequential': True,
                      'description': 'Multi-level approval workflow for Transfer Certificate requests'})
        if not wf.steps.exists():
            ApprovalStep.objects.bulk_create([
                ApprovalStep(workflow=wf, name='Class Teacher Approval', step_order=1, approver_type='class_teacher'),
                ApprovalStep(workflow=wf, name='Admin Review', step_order=2, approver_type='role',
                             approver_role='school_staff'),
                ApprovalStep(workflow=wf, name='Principal Approval', step_order=3, approver_type='role',
                             approver_role='school_admin')])
        steps = list(wf.steps.order_by('step_order'))
        rtype, _ = RequestType.objects.get_or_create(
            slug='transfer-certificate',
            defaults={'name': 'Transfer Certificate (TC)', 'category': 'administrative',
                      'description': 'Request for Transfer Certificate when leaving the school',
                      'requires_clearance': True, 'requires_payment': True, 'payment_amount': Decimal('500.00'),
                      'approval_workflow': wf, 'allowed_roles': ['parent'], 'display_order': 1,
                      'form_schema': {'fields': [
                          {'name': 'reason', 'type': 'textarea', 'label': 'Reason for Transfer', 'required': True},
                          {'name': 'transfer_to', 'type': 'text', 'label': 'Transferring To (School/City)', 'required': True},
                          {'name': 'last_working_day', 'type': 'date', 'label': 'Last Working Day', 'required': True}]}})
        student = next(s for s in self.students if self.student_grade[s.pk] == 7 and s not in self.demo_children)
        submitted = self.now - timedelta(days=3)
        req = Request.objects.create(
            organization=self.org, request_type=rtype, submitted_by=self.principal_user,
            title=f'Transfer Certificate - {student.first_name} {student.last_name} (Class 7)',
            description='Family is relocating to another city.',
            form_data={'student_id': str(student.pk), 'student_name': f'{student.first_name} {student.last_name}',
                       'reason': 'Parent transferred to another city', 'transfer_to': 'Sample Public School, Nagpur',
                       'last_working_day': str(self.today + timedelta(days=14))},
            status='pending_approval', priority='normal', current_step=steps[-1], payment_status='pending',
            payment_amount=Decimal('500.00'), submitted_at=submitted)
        approvals = []
        for i, step in enumerate(steps):
            done = step is not steps[-1]
            approvals.append(RequestApproval(
                request=req, approval_step=step, status='approved' if done else 'pending',
                approved_by=self.teacher_users[(i * 3) % len(self.teacher_users)] if done else None,
                comments='Reviewed, no dues from class.' if done else '',
                actioned_at=submitted + timedelta(hours=20 * (i + 1)) if done else None,
                due_date=self.today + timedelta(days=3)))
        RequestApproval.objects.bulk_create(approvals)
        RequestHistory.objects.bulk_create([
            RequestHistory(request=req, action='submitted', action_by=self.principal_user, previous_status='draft',
                           new_status='pending_approval', comments='Submitted at the school office'),
            RequestHistory(request=req, action='approval_given', action_by=self.teacher_users[0],
                           previous_status='pending_approval', new_status='pending_approval',
                           comments='Class teacher approved')])
        self._count('transfer_requests', 1)

    # -- 12. ID cards -----------------------------------------------------
    def _id_cards(self):
        from id_cards.models import IDCard, IDCardSettings
        IDCardSettings.objects.create(organization=self.org, validity_text=f'Valid for academic year {self.ay.name}',
                                      back_side_text='If found, please return to Demo Academy, 123 Sample Street, Pune.',
                                      primary_color='#1e40af')
        cards = [IDCard(organization=self.org, student=s, card_number=f'DA-ID-{i + 1:04d}', status='ready_to_print',
                        issued_at=self.now - timedelta(days=1), academic_year=self.ay,
                        section=self.student_section[s.pk]) for i, s in enumerate(self.newest_students)]
        IDCard.objects.bulk_create(cards)
        self._count('id_cards', len(cards))

    # -- 13. library ------------------------------------------------------
    def _library(self):
        from library.models import BookCategory, Book, BookCopy, BookIssue
        org, school, today, rng = self.org, self.school, self.today, self.rng
        cats = {n: BookCategory(organization=org, school=school, name=n)
                for n in sorted({b[2] for b in BOOKS})}
        BookCategory.objects.bulk_create(cats.values())
        books, copies = [], []
        acc = 0
        for i, (title, author, cat) in enumerate(BOOKS):
            n_copies = 2 + (i % 3 == 0)
            books.append(Book(organization=org, school=school, category=cats[cat], title=title, author=author,
                              language='Hindi' if cat == 'Literature' and i % 2 else 'English',
                              total_copies=n_copies, available_copies=n_copies))
            for _ in range(n_copies):
                acc += 1
                copies.append((books[-1], acc))
        Book.objects.bulk_create(books)
        copy_objs = [BookCopy(organization=org, school=school, book=b, accession_number=f'LIB-{n:04d}')
                     for b, n in copies]
        BookCopy.objects.bulk_create(copy_objs)

        librarian = self.support_users[1]
        borrowers = [self.student_users[s.pk] for s in self.member_students]
        demo_student_user = self.student_users[self.demo_student.pk]
        issues, issued_copy_ids = [], set()
        by_book = defaultdict(list)
        for c in copy_objs:
            by_book[c.book_id].append(c)
        plan = [  # (borrower index, issued days ago, due days ago (positive=overdue), returned)
            (0, 20, 6, False), (1, 24, 10, False), (2, 30, 16, False), (3, 28, 14, False), (4, 18, 4, False),
            (0, 5, -9, False), (5, 6, -8, False), (6, 4, -10, False), (7, 8, -6, False),
            (8, 40, 26, True), (9, 38, 24, True), (10, 35, 21, True), (11, 33, 19, True), (3, 45, 31, True),
        ]
        for j, (bi, ago, over, returned) in enumerate(plan):
            book = books[(j * 3 + 1) % len(books)]
            copy = next(c for c in by_book[book.pk] if c.pk not in issued_copy_ids)
            issued_copy_ids.add(copy.pk)
            issued = today - timedelta(days=ago)
            due = today - timedelta(days=over)
            issues.append(BookIssue(
                organization=org, school=school, book_copy=copy, borrower=borrowers[bi], issued_by=librarian,
                issued_date=issued, due_date=due, returned_date=(due - timedelta(days=1)) if returned else None,
                returned_to=librarian if returned else None, is_active=not returned))
            if not returned:
                copy.status = 'issued'
                book.available_copies -= 1
        BookIssue.objects.bulk_create(issues)
        BookCopy.objects.bulk_update([c for c in copy_objs if c.pk in issued_copy_ids and c.status == 'issued'],
                                     ['status'])
        Book.objects.bulk_update(books, ['available_copies'])
        self._count('books', len(books))
        self._count('book_copies', len(copy_objs))
        self._count('book_loans_overdue', sum(1 for i in issues if i.returned_date is None and i.due_date < today))

    # -- 14. transport ----------------------------------------------------
    def _transport(self):
        from transport.models import Vehicle, Driver, BusStop, Route, RouteStop, StudentStopAssignment
        org, rng = self.org, self.rng
        vehicles = [Vehicle(organization=org, vehicle_number=f'MH 00 XX {1001 + i}', vehicle_type='bus', make='Sample Motors',
                            model='School Bus', year_of_manufacture=2020 + i, seating_capacity=40 + 4 * i,
                            registration_expiry=self.today + timedelta(days=300 + 40 * i),
                            insurance_expiry=self.today + timedelta(days=120 + 70 * i),
                            fitness_expiry=self.today + timedelta(days=200 + 30 * i), status='active')
                    for i in range(3)]
        Vehicle.objects.bulk_create(vehicles)
        names = [('Ramesh', 'Yadav'), ('Santosh', 'Pawar'), ('Iqbal', 'Khan')]
        helpers = [('Dinesh', 'More'), ('Mukesh', 'Gaikwad'), ('Sunil', 'Jadhav')]
        drivers = [Driver(organization=org, first_name=f, last_name=l, phone=FAKE_PHONE.format(30000 + i),
                          role='driver', assigned_vehicle=vehicles[i], license_number=f'DL-DEMO-{i + 1:04d}',
                          license_expiry=self.today + timedelta(days=500))
                   for i, (f, l) in enumerate(names)]
        helper_objs = [Driver(organization=org, first_name=f, last_name=l, phone=FAKE_PHONE.format(30100 + i),
                              role='helper', assigned_vehicle=vehicles[i]) for i, (f, l) in enumerate(helpers)]
        Driver.objects.bulk_create(drivers + helper_objs)
        route_defs = [('Route 1 - Kothrud', 'R1', ['Karve Road Chowk', 'Paud Road Corner', 'Kothrud Depot', 'Bhusari Colony']),
                      ('Route 2 - Baner', 'R2', ['Baner Road Chowk', 'Balewadi Phata', 'Pashan Circle', 'Aundh Gaon']),
                      ('Route 3 - Hadapsar', 'R3', ['Magarpatta Gate', 'Hadapsar Gadital', 'Fatima Nagar', 'Wanowrie Chowk'])]
        stops, routes, rstops = {}, [], []
        for r, (name, code, stop_names) in enumerate(route_defs):
            route = Route(organization=org, name=name, code=code, route_type='both', vehicle=vehicles[r],
                          driver=drivers[r], helper=helper_objs[r], pickup_start_time=time(6, 45 + 5 * r),
                          drop_start_time=time(14, 30))
            routes.append(route)
            for k, sname in enumerate(stop_names):
                stop = BusStop(organization=org, name=sname, code=f'{code}-S{k + 1}', stop_type='both', max_students=15)
                stops[(r, k)] = stop
        Route.objects.bulk_create(routes)
        BusStop.objects.bulk_create(stops.values())
        for r in range(3):
            for k in range(4):
                rstops.append(RouteStop(route=routes[r], bus_stop=stops[(r, k)], sequence=k + 1,
                                        pickup_time=_hm(6 * 60 + 45 + 5 * r + 8 * k),
                                        drop_time=_hm(14 * 60 + 30 + 8 * k),
                                        distance_from_previous=Decimal('2.5')))
        RouteStop.objects.bulk_create(rstops)

        riders = list(self.demo_children) + [self.demo_student]
        pool = [s for s in self.students if s not in riders]
        rng.shuffle(pool)
        riders += pool[:87]
        assigns = []
        for i, s in enumerate(riders):
            r = 0 if s in self.demo_children or s is self.demo_student else i % 3
            stop = stops[(r, rng.randint(0, 3))]
            assigns.append(StudentStopAssignment(student=s, academic_year=self.ay, pickup_stop=stop, pickup_route=routes[r],
                                                 drop_stop=stop, drop_route=routes[r]))
        StudentStopAssignment.objects.bulk_create(assigns)
        self._count('bus_routes', 3)
        self._count('bus_riders', len(assigns))
