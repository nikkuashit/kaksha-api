# Onboarding data import

An admin downloads ONE Excel workbook (an Instructions sheet + one sheet per dataset), fills it and uploads it.
Each dataset can also be downloaded/uploaded alone (xlsx or csv).

Semantics (fixed, do not change per dataset):

* create new rows, UPDATE rows that match the natural key, **never delete** anything missing from the file;
* upload = parse + validate only (no writes); commit = separate, chunked, resumable calls;
* every row is applied in its own atomic block: a bad row never blocks the others;
* the grey example row of the template is ignored on upload (a row equal to the example is skipped);
* uploading the same file twice must make the second run all `unchanged`.

## API (all school-admin only, tenant scoped, mounted at `/onboarding/`)

| Method | URL | Purpose |
| --- | --- | --- |
| GET | `datasets/` | registry + status (`existing_count`, `last_import`, `dependencies_met`) |
| GET | `template/?datasets=a,b` | full workbook (default all datasets) |
| GET | `datasets/<key>/template/?file_format=xlsx\|csv` | one dataset |
| POST | `runs/` | multipart `file` (+ `dataset` for a CSV): validate only; returns counts + issues |
| GET | `runs/<id>/?dataset=&status=all\|error\|warning\|ok&page=&page_size=` | summary + paged rows |
| POST | `runs/<id>/commit/` | `{limit<=100, valid_only}`; call until `done`; `next_offset` is authoritative |
| GET | `runs/<id>/errors/` | xlsx of failed rows, template columns + "What to fix" (re-uploadable) |
| DELETE | `runs/<id>/` | cancel (drops the stored upload) |

Limits: 5 MB, 2000 rows per sheet, 10000 rows per file, zip-bomb guards (reused from `academics/student_import.py`).
Commit refuses (409 `has_errors`) when any row has an error unless `valid_only=true`.
Uploads are throttled with scope `onboarding_upload`, commits with `import_commit`.

## The Dataset contract (`onboarding/registry.py`)

```python
class Dataset:
    key, label, description, feeds, sheet_name, order        # identity / UI texts
    depends_on = ()        # hard deps: shown as "needs X first" in status; also ordering
    soft_depends_on = ()   # ordering only
    columns = (Column(...),)     # name, label, required, type text|int|decimal|date|bool|choice,
                                 # choices, choice_aliases, help, example, max_length, aliases, lookup, min/max
    natural_key = ('col', ...)   # identifies a row
    module_link = '/admin/...'   # where the data shows up in the web app

    lookup_values(org) -> {list_name: [str]}      # dropdown sources, MUST be tenant scoped
    existing_count(org) -> int                    # MUST be tenant scoped
    prepare(ctx)                                  # optional, once per run
    natural_key_of(ctx, row) -> hashable | None   # duplicate detection inside the file (default: key cells lower-cased)
    validate_row(ctx, row)                        # domain rules; row.error(col, msg) / row.warn(col, msg)
    plan_row(ctx, row) -> 'create'|'update'|'unchanged'      # read-only dry run
    apply_row(ctx, row) -> 'created'|'updated'|'unchanged'   # writes; raise RowError(msg) to fail only this row
```

Before `validate_row` the framework has already done, per row: required check, type parsing into `row.values`
(`date`, `int`, `Decimal`, `bool`, canonical choice, `str`; `None` = blank), max length, choice matching
(case-insensitive, `choice_aliases`), removal of a leading `=`/`@` in text, duplicate natural key (later row gets the error).
Rows with errors are never planned or applied.

`ctx` (`ImportContext`): `organization`, `school`, `user`, `profile`, `today`, `mode` (`validate`|`commit`);
`ctx.rows('other_key')` = the valid rows of another sheet in the SAME upload (those datasets are validated first, in dependency
order) so a reference can resolve from the workbook OR from the database; `ctx.has_sheet(key)`;
`ctx.memo(name, factory)` for per-run indexes (cleared with `ctx.forget()` before every apply, so never rely on
memoised data inside `apply_row`: query the database).

`row`: `number` (spreadsheet row), `raw` (cleaned text per column), `values` (typed), `scratch` (dict to hand resolved things
from validate to plan/apply), `error()/warn()`.

Rules that every dataset must follow:

1. Tenant scope every query (`organization=ctx.organization`; models without an organization column via their parent).
   Use `Model.all_objects` for TenantScoped models (the scoped manager depends on the request context).
2. Match existing rows case-insensitively on the natural key; never delete; update only columns the admin filled
   (blank cell = keep the existing value) unless blank is meaningful.
3. `apply_row` must be idempotent and return `unchanged` when nothing differs (this is what makes re-uploads safe).
4. Messages are plain language for a school admin ("Class "9" was not found..."), no stack traces or field names.
5. Cross-sheet references: look in `ctx.rows(other)` AND the database. An unresolvable reference is an **error** on that
   cell (a missing *optional* person like a class teacher is a **warning**).
6. Anything written to a sheet goes through `parsing.export_cell` (templates and error report already do it).
7. Reuse helpers in `datasets/_academic.py` (year/grade resolution) and `academics.student_import` (`parse_date`, `normalize_phone`, ...).

### Results extras (downloadable artefacts such as generated logins)

`ctx.add_extra(name, filename, columns, rows=())` (rows = dicts keyed by `columns`) hands a file to the client with the
commit response. Each commit chunk returns `extras: {name: {filename, columns, csv, count}}`; `csv` carries the header row
only in the chunk with `offset == 0`, so the client concatenates the chunks (call `add_extra` with no rows in `prepare` when
`ctx.mode == 'commit'` so the header is present even if the first chunk produced no rows). Cells go through `export_cell`.
Plaintext passwords live ONLY here: never put them in `row.scratch`-derived output, messages or the stored run.
Several datasets may add to the same `name` (students and parents share `credentials`, same columns as the old student import).

## Add a dataset (recipe)

1. Create `onboarding/datasets/<key>.py`, subclass `Dataset`, fill the attributes and the five methods above, end with
   `register(MyDataset())`. Use `onboarding/datasets/holidays.py` (simple) or `classes_sections.py` (cross-sheet) as a model.
2. Add ONE line to `onboarding/datasets/__init__.py`: `from . import <key>  # noqa: F401`.
3. Put `depends_on` / `soft_depends_on` (keys in `registry.PLANNED_KEYS` are allowed before they exist).
   Example row: required columns need an `example`; use an obviously fake key such as `EXAMPLE ...`. The template example
   row is ignored on upload only while ALL its cells are unchanged.
4. Run `pytest tests/onboarding`: `test_contract.py` runs the generic contract (columns, example parses, template builds,
   tenant-scoped helpers, lookup lists exist) against EVERY registered dataset automatically.
5. Add `tests/onboarding/test_<key>.py` covering your domain rules, create/update/unchanged, and a cross-tenant case
   (see `test_flow.py`, `test_security.py`).
6. Nothing else changes: the templates, upload, validation review, commit loop, error report, status API and web screen
   pick the dataset up from the registry (the web app reads `GET datasets/`). Add `module_link` for the post-import link.

## Model limits found while building phase 1 (later datasets will meet similar ones)

* `Section` has no capacity field: capacity is derived from `RoomLayout.total_seats` (desks). A section's room is
  `room_number` (free text) + optional `room_layout` FK. The classes sheet therefore has no capacity column.
* `Subject` has only code/name/description/is_active: no core/elective type. Class links are `Grade.subjects` (M2M per grade
  per academic year); `Course` (section+subject+teacher) is a separate assignment not covered here.
* `Grade` is unique per (academic_year, number); the Grade number must be -10..15 and is synced from `GradeType` when set.
  Grade, Section have no organization column (scope with `academic_year__organization`); AcademicYear/Subject/Holiday/
  RoomLayout/Department/GradeType do.
* `Holiday` has no academic year, no student/staff switch and no end date (a range is expanded to one row per day);
  `applicable_departments` is the only audience control. Type choices are national/religious/school/vacation.
* `AcademicYear.save()` demotes other current years itself; no overlap rules exist in the model (the dataset only warns).
* Class teacher is a `UserProfile` (resolved via `EmployeeProfile.employee_code` or `User.username`).

## Students and Parents (`datasets/students.py`, `parents.py`)

`students` (depends on `classes_sections`, soft in practice: classes may also already exist in the database) has the
student-import columns (first/last name, admission number, date of birth, gender, grade, section, roll number, father/mother/
guardian name, parent phone/email, address, blood group, admission date) plus `academic_year`. It does not re-implement the
import: it calls `academics.student_import.validate_rows` once per run (in `prepare`) and `_write_row` per row, so parent
matching (phone, then email), siblings sharing a parent, duplicate-student warnings (name + DOB, a warning, not an error),
blood-group handling, login creation, the normal `Student` create (ID card auto-issue) and the update path are identical.
Two backward-compatible additions to `student_import`: `validate_rows(..., section_lookup=)` (classes are looked up in the
DB per academic year AND in the same workbook's `classes_sections` rows; blank year = the current year, then any open year)
and `create_parent()` (the parent+login creation `_write_row` already did, now reusable).
Re-upload: a student is `unchanged` when no filled cell differs, the section is the same and the parent link exists.
Only filled cells update (blank keeps the value). Never changes passwords. Credentials: `extras.credentials` (CSV, header
`CREDENTIAL_HEADERS`): new students and new parents only.

`parents` (depends on `students`) adds guardians beyond the first: student admission number, parent name, relationship
(father/mother/guardian/other; other is stored as guardian), phone, email, primary contact, custody, can pick up, emergency
contact, lives with, portal access, call order, address, occupation, alternate phone. Natural key = admission number + phone
(or email). The student comes from the DB or the same workbook; the parent is matched like the student import (phone, then
email) so a parent already created by the Students sheet is reused. For an existing (shared) parent only contact details
are filled in/corrected, name and relation are never changed. `is_primary=Yes` demotes the student's other primary link.
Blank flag = keep (new links: model defaults, portal access on). Links are never ended or deleted.

Limits: leading zeros lost by Excel (a number cell `007` saved as `7`) cannot be recovered: format the admission column as
Text (`007` typed as text is kept and is a different student from `7`). `1001.0` is read as `1001`. Student has no
previous-school field, so none is imported. There is no `other` relation on `Parent`. A new parent needs a phone (the login
username comes from it); an e-mail alone only matches existing parents. The echoed row data of a run (and the error
report) includes the blood group, like every other column; the run is admin-only and the plaintext passwords are not stored.

## Notes: exam / fee / leave datasets

All four use a type column (`kind` / `row_type`) so one sheet carries several related record types. Blank cell = keep
the existing value; nothing is ever deleted; no invoices, student fees or leave balances are generated.

* `exam_types_grading` (`kind` = `exam_type` | `grading_scale` | `setting`). Exam type: code (derived from the name when
  blank), default max marks, weightage, order, active. Grading scale: one band per row (scale name repeated), grade,
  from %, to %, grade point, remark, default scale. Setting: `report_card_board`, `report_card_language`.
  Bands: min<=max is an error; overlapping more than a single point (in the file or against bands saved for that scale
  and not set by the file) is an error on the later row; touching at one point and gaps larger than 1% (or not
  reaching 0-100) are warnings. Limits: `ExamType` has no pass marks (set per `Exam`), `SchoolSettings` has no pass
  percentage or rounding rule, and `GradingSystem` (second parallel grade table, read first by `ExamResult`) is not
  imported: the exam screens and report cards read `GradingScale`/`GradeRange`.
* `fee_heads` (`row_type` = `head` | `receipt_template`): `FeeHead` by code, plus the single `ReceiptTemplate`
  (header, footer, terms, prefix, breakdown switch, signatory). The logo is an upload and is skipped.
* `fee_structures` (depends on `fee_heads`; soft on academic_year, classes_sections): key = year + class + fee name.
  Year, class and head resolve from the workbook rows or the database; unresolved = error. A `FeeType` (the fee name,
  required by the model) is created on demand. Late fee rules are columns of `FeeStructure` and are included.
  Limits: no section applicability and no installments (only frequency + one due day); `FeeDiscount` rules are
  student-linked concessions, out of scope. A blank `max_late_fee` keeps the current cap (cannot be cleared by upload).
* `leave_types_policies` (`kind` = `leave_type` | `leave_policy`): `LeaveType` by code, `LeavePolicy` by leave type + name.
  List types above the policies using them (rows apply in file order). Policies are scoped by designation only
  (names/codes, DB lookup; an unknown designation is an error so a policy never silently widens to everyone); the model has
  no department/role scope and no probation rules. `LeavePolicy.save()` creates no balances. Holidays are unrelated to
  leave: `LeaveRequest` counts all calendar days; `is_applyable = No` marks calendar-only types.

## Notes: rooms / departments / staff datasets

* `rooms` (`RoomLayout` + `Desk`): one row per room, key = name (case-insensitive). Columns: name, rows (1-30), desks per row
  (1-30), seats per desk (1-3, default 2), notes, active. A new room gets a full grid of active desks. On update, a blank cell
  keeps the value; the grid is only changed (desks added, desks outside the grid removed, seat counts reset) when NO
  `SeatingAssignment` exists on the room: otherwise the row gets a warning and only the notes / active flag are updated. Aisle
  desks (inactive) inside the grid are kept. `classes_sections.room_layout` resolves from the Rooms sheet or the database
  (`soft_depends_on = ('rooms', 'staff')` orders them first). Limit: the model has no room number / capacity field apart from
  the desks (capacity = sum of desk seats).
* `departments_designations`: one sheet, key = (`type`, name). Columns: type, name, code (generated from the name when blank for
  new rows, unique per school), parent department, category (department: academic / non_academic / administrative;
  designation: teaching / non_teaching / administrative / management), level, can approve leave, description, active.
  Limit: neither `Department` nor `Designation` has a parent/department field, so `parent_department` is only checked
  (warning if unknown) and never stored. Holidays now resolve their departments from this sheet too.
* `staff` (`User` + `UserProfile` + `hr.EmployeeProfile`): key = employee code (per school, case-insensitive; the same code in
  another school is unrelated). Roles: school_staff (teacher), school_admin, counsellor, clerk, accountant, nurse (what the
  admin user API allows; `driver` cannot be created there). New people get a generated username and a one-time password
  (`accounts.utils`, `must_change_password`), delivered ONLY in the commit response as `extras.staff_credentials` (CSV chunks:
  concatenate them, header in the chunk with offset 0). Passwords are not stored in the run, the row results or the audit log;
  if the response of a chunk is lost the passwords of that chunk are gone (reset them in Users). Updates never touch passwords.
  Email must be unique across the whole platform (like the admin API), an invalid or used email is an error; an invalid phone
  is an error, a duplicate phone only a warning. Unknown department / designation / reporting manager are warnings (left blank);
  a manager listed later in the sheet is linked when its row is applied; a reporting loop is a warning. An admin cannot change
  their own role. Quirks: the EmployeeProfile is created BEFORE the UserProfile so the hr signal does not add the default
  "Administration" department and "Staff" designation; non-teaching roles also get an EmployeeProfile; no qualification
  field exists on any staff model; leave balances are created by the HR module from the policies on first read, not here.
  `classes_sections.class_teacher` resolves staff rows of the same workbook (teacher roles only) or the database.
* Framework changes: `Column.min_value/max_value` also bound the YEAR of `date` columns (default 1990-2100, which rejected
  staff birth dates); `classes_sections` teacher lookup by employee code is limited to teacher roles.

## Notes: inventory_items

* `inventory_items` maps to `inventory.Asset` (fixed assets, one row per tagged item). Key = asset code (case-insensitive, per
  school). The inventory module has NO consumable stock: no quantity, unit, reorder level, supplier master, opening stock or
  stock ledger/transactions, so the sheet has none of those columns (there is nothing to overwrite or adjust).
  Columns: asset code, item name, category, purchase date, purchase cost, vendor (free text), invoice number, serial number,
  barcode (unique per school), manufacturer, model number, condition, status, location, warranty end date, notes.
* Asset has no `is_active`: use Status (retired / disposed / lost). Purchase date and cost are required by the model for NEW
  items (errors otherwise); on update blank keeps the value. Warranty before purchase date is an error (checked against the
  existing purchase date on update). Cost max 2 decimals, at least 0.01. Current value is calculated by the model and recomputed
  when cost, purchase date or category change. `assigned_to`, salvage value, insurance, disposal fields and photo are not imported.
* Category (name or code) is created when missing (code generated from the name, warning shown). Location resolves an
  `AssetLocation` by name or room number; a name that only exists as a room (`rooms` sheet of the same workbook, or a seating
  room) creates a classroom `AssetLocation`; unknown = warning, saved without location. Feature gating (`inventory`) is not
  enforced by the onboarding API.

## Notes: library_books

* `library_books` (`library.Book`, optional `BookCategory`): one row per title. Columns: title, author(s), ISBN, publisher,
  edition, language, category, publication year, pages, number of copies, description, active. Key = ISBN (hyphens/spaces
  stripped, `x` -> `X`, stored normalised) when present, else title + author (case-insensitive, per school; the same ISBN in
  another school is unrelated). A bad ISBN check digit / length is only a warning (the model has no ISBN validation, max 17
  characters is an error). A row with an ISBN that matches no book but whose title + author match a book catalogued without an
  ISBN fills in the ISBN instead of creating a duplicate. With no ISBN and no author, a title shared by several books is an error.
  Author is required for a new book (the model and the admin API require it). Category is matched case-insensitively and
  created when missing. Blank cell = keep the value; new books get language English, 1 copy, active.
* Copies: the normal create path (`BookViewSet`) only stores `total_copies` / `available_copies` and generates NO `BookCopy`
  rows or accession numbers (copies are added one by one in the Copies screen), so the import does the same. On update the
  number only RAISES stock (`total` and `available` both grow by the difference); a lower number is ignored with a warning,
  issued/existing copies are never touched. Limits: `Book` has no subject, price or shelf/location field, so there are no such
  columns; the cover image is an upload and is skipped.
