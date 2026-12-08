# School groups (chains)

One tenant per school stays as is. A **SchoolGroup** is an owner layer above several
Organizations (schools). Staff and parents keep their separate per-school logins; billing
stays per school (`tenants/pricing.py`, Rs 10/student) with a rolled-up total for the group.

## Data model (`tenants/migrations/0005_school_groups.py`, `accounts/migrations/0008_school_groups.py`)

| Model | Fields |
|---|---|
| `SchoolGroup` | id (uuid), name, slug (unique), contact_email, contact_phone, is_active, created_at, updated_at |
| `Organization.group` | FK -> SchoolGroup, null, `SET_NULL`, `related_name='organizations'`. A school is in at most one group. |
| `GroupMembership` | user (auth User), group, role `owner` / `viewer`, is_active; unique (user, group) |
| `UserProfile.role = 'group_admin'` | `organization` is NULL (like super_admin). Created only through `/tenants/groups/<id>/members/`. |

## How access works

`TenantMiddleware` (tenants/middleware.py) handles a `group_admin` JWT user:

* A group_admin never gets an "own school". With **no** `X-Org-Slug` no school is resolved, and every
  school-scoped endpoint answers 403 (`IsSameTenant` fails closed). There is no fallback, not even in DEBUG.
* With `X-Org-Slug: <school>`:
  * school unknown or inactive -> 404 `unknown_organization`
  * school outside the user's groups, or membership inactive, or group inactive -> 403 `organization_mismatch`
  * school in a group where the user has an active membership -> `request.organization` = that school and a
    request-scoped `GroupAccess(user, school, group, role)` is set (`tenants/context.py`).
* `accounts.permissions.get_role(user)` returns **`school_admin`** while that context is set (owners and
  viewers), so every permission class, `TenantScopedViewSetMixin` queryset and `IsSameTenant` works unchanged.
  `get_raw_role(user)` returns the stored role. Outside a school request the role stays `group_admin`, which no
  school permission class accepts.
* Group-level paths (`/groups/...`, `/auth/...`, `/tenants/groups/...`) ignore the slug header entirely
  (no school is resolved there), so a stale slug in the browser cannot break the group screens.
* Viewers: the middleware answers 403 `group_viewer_read_only` to POST/PUT/PATCH/DELETE (except changing their own
  password) and 403 `group_viewer_restricted` for `/health/*` and `/conduct/*` (medical records, behaviour log
  with private notes, counsellor entries). Defence in depth: `can_see_medical_fields`,
  `can_see_private_behaviour_notes`, `conduct.access.is_counsellor_or_admin` and `health.access.can_manage_health`
  are all False for a viewer, so even an endpoint added later does not leak (e.g. `blood_group` is stripped from
  student payloads).
* Owners get school_admin powers everywhere, including clinical/pastoral data (same as the principal).

### Roles matrix

| Situation | Result |
|---|---|
| owner, slug of school in group | school_admin in that school |
| viewer, slug of school in group | school_admin READ ONLY, no `/health/`, `/conduct/`, no blood group / private notes |
| group_admin, no slug | 403 on school endpoints (group endpoints work) |
| group_admin, slug of school outside group / other group / ungrouped | 403 |
| group_admin, unknown or inactive school slug | 404 |
| inactive membership or inactive group | membership ignored: no groups in `/groups/mine/`, 403 on schools, 404 on `/groups/<id>/...` |
| owner of group A, anything of group B | 403 (school) / 404 (`/groups/<B>/...`) |
| super_admin | unchanged; may use `/groups/...` for any group and `/tenants/groups/...` |
| school_admin / staff / parent | 403 on `/groups/...`; their own school only |

### Audit

Writes made while acting use the existing audit helper: the row belongs to the school's organization and the actor is
the group admin's profile, with `changes.extra = {acted_by_group_admin: <username>, group_role, group_id}`. The
school's `/tenants/audit-log/` therefore shows them (`user_role: "group_admin"`). Group-level actions (attach, detach,
member add/update/remove, exports) are logged too: `group_attach` / `group_detach` on the school, `create` on the new
school with `created_in_group`, `group_member_add|update|remove` (no organization).

## Endpoints

### Owner / viewer endpoints (`/groups/`, `tenants/urls_groups.py`)

`GET /groups/mine/` (group_admin; super_admin gets every group with role `super_admin`)
```json
{"groups": [{"id": "...", "name": "Chain One", "slug": "chain-one", "role": "owner",
  "schools": [{"id": "...", "slug": "g1a", "name": "G1 School A", "short_name": "", "location": "Korba",
               "is_active": true, "subscription_status": "trial", "student_count": 412}]}]}
```

`GET /groups/<id>/dashboard/` (owner, viewer, super_admin). Cached 5 minutes (key: group + schools + latest
attendance-settings change + date). Per school a bounded number of queries independent of the student count.
```json
{"group": {"id": "...", "name": "Chain One"}, "generated_at": "2026-12-08T10:00:00Z",
 "totals": {"schools": 3, "students": 900, "staff": 70, "fees_billed": 1200000.0, "fees_collected": 800000.0,
            "fees_outstanding": 400000.0, "attendance_percent_today": 93.4, "chronic_absent_students": 12},
 "schools": [{"slug": "g1a", "name": "G1 School A", "students": 400, "staff": 30,
              "attendance_percent_today": 94.0, "sections_not_marked": 1, "fees_billed": 500000.0,
              "fees_collected": 350000.0, "fees_outstanding": 150000.0, "collection_percent": 70.0,
              "chronic_absent_students": 5, "subscription_status": "trial"}]}
```
Definitions: students = active, not deleted; staff = active/on-leave employees; fees = `StudentFee` (waived/cancelled
excluded, late fees excluded) of each school's current academic year (all years if none is current); outstanding =
billed - collected; attendance % = present / marked students today (daily or period mode via
`attendance_modes.derive_day_status`, reusing `reports.principal_today`), `null` when nothing is marked; sections_not_marked
and chronic counts reuse the principal-today / `report_tools.absence.chronic_summary` helpers. Only ACTIVE schools are included.

`GET /groups/<id>/billing/`: per school `calculate_pricing(active students)` plus `total`; `amount_payable` is always 0.
```json
{"group": {"id": "...", "name": "Chain One"},
 "schools": [{"slug": "g1a", "name": "...", "subscription_status": "trial", "student_count": 4, "price_per_student": 10.0,
              "subtotal": 40.0, "gst_rate": 0.18, "gst_amount": 7.2, "max_gst": 50.0, "calculated_total": 47.2,
              "amount_payable": 0.0, "billing_enabled": false}],
 "total": {"student_count": 9, "subtotal": 90.0, "gst_amount": 16.2, "calculated_total": 106.2,
           "amount_payable": 0.0, "billing_enabled": false}}
```

`GET /groups/<id>/reports/<students|fees|attendance>/?format=json|csv|xlsx|pdf` (default json, paged with
`page`/`page_size<=200`: `{count,next,previous,results:[{column: value}],columns:[...]}`). Throttle scope `report_export`.
Renderers are `report_tools.renderers` (formula-injection guard; `&watermark=1&watermark_text=` applies to pdf).
Every row carries the school name. Download name `<group-slug>-<kind>-<date>.<ext>`.
* `students`: owners and super_admin only. Columns School, Admission no, Student, Class, Status, Gender, Date of birth, Phone, Email.
* `fees`: owners and viewers. Columns School, Admission no, Student, Class, Status, Fee, Due date, Billed, Paid, Balance, Fee status.
* `attendance`: owners and viewers. One row per school: School, Date, Students, Marked, Present, Attendance %,
  Sections not marked, Chronic absentees.
Viewer exports never contain student phone/email.

`POST /groups/<id>/schools/` (owner or super_admin; viewer 403; another group's id 404) creates a school in the group.
Reuses `tenants.provisioning.create_school_with_admin`, which is the same code as `bootstrap_school` (SignupSerializer:
Organization + School + trial Subscription + AttendanceSettings + school_admin user, then SchoolSettings + current
academic year). Same slug rules and uniqueness as signup (lowercase, not reserved, unique).
```json
{"name": "New Branch", "slug": "new-branch", "email": "branch@example.com", "phone": "9876543210",
 "admin_username": "optional (default admin_<slug>)", "admin_email": "principal@example.com",
 "clone_from": "g1a", "clone": ["fee_structures","fee_heads","grading","holidays","leave_policies","settings","receipt_template","exam_types"]}
```
`clone_from` must be a school of THIS group (400 otherwise); `clone` defaults to all items when `clone_from` is given and
is an error without `clone_from`. 201 response (header `Cache-Control: no-store`; the password is shown once and
`must_change_password` is true):
```json
{"school": {"id": "...", "slug": "new-branch", "name": "New Branch", "short_name": "", "location": "",
            "is_active": true, "subscription_status": "trial", "student_count": 0},
 "admin": {"username": "admin_new-branch", "email": "principal@example.com", "password": "...",
           "must_change_password": true, "note": "Shown once. Pass it on privately."},
 "cloned": {"fee_heads": 2, "fee_structures": 1, "grading": 1, "holidays": 1, "leave_policies": 1, "exam_types": 1, "settings": 2, "receipt_template": 1}}
```
Validation errors are 400 keyed `name, slug, email, admin_username, admin_email, clone_from, clone`.
Everything runs in one transaction: any failure (including mid-clone) rolls back the school, the admin and all copies.

What each clone item copies (config only; created with the models' normal `create`, owned by the new school;
existing rows with the same natural key are skipped):

| item | copies | notes |
|---|---|---|
| `fee_heads` | FeeHead | by code |
| `fee_structures` | FeeType + FeeStructure of the source's current year into the new school's current year | missing grade levels (GradeType + Grade) are created without sections or subjects |
| `grading` | GradingScale + GradeRange, GradingSystem | |
| `holidays` | hr.Holiday | applicable departments not copied |
| `leave_policies` | LeaveType + LeavePolicy | designation restrictions are not copied |
| `settings` | SchoolSettings (admission prefix, roll-number sort, report card board/language) + AttendanceSettings | school name, contact, logo, current year are NOT copied |
| `receipt_template` | ReceiptTemplate | logo not copied |
| `exam_types` | ExamType | |

Never copied: users, staff, students, parents, fees owed or paid, marks, attendance, sections, files.

### Platform management (super_admin only, `/tenants/groups/`)

* `GET/POST /tenants/groups/`, `GET/PATCH/PUT/DELETE /tenants/groups/<id>/` (DELETE refused while schools are attached;
  deactivate with `is_active=false` instead). Body: `{name, slug, contact_email?, contact_phone?, is_active?}`; response
  adds `school_count` and `schools`.
* `POST /tenants/groups/<id>/attach/` and `/detach/` with `{"organization": "<slug>"}`. 400 when the school is in another group.
* `GET /tenants/groups/<id>/members/` -> `{results: [{id, user_id, username, email, name, role, is_active, must_change_password}]}`
* `POST /tenants/groups/<id>/members/`
  * existing group_admin account: `{"role": "owner|viewer", "username": "ga-1", "is_active": true}`. Re-posting updates role / is_active.
  * new account: `{"role": "owner", "new_user": {"email": "boss@chain.com", "first_name": "Big", "last_name": "Boss", "username": "optional"}}`
    -> 201 `{membership, credentials: {username, password, must_change_password: true}}`, password shown once.
  * a school user's username is rejected (a group_admin has no school; accounts are not converted).
* `DELETE /tenants/groups/<id>/members/?username=ga-1` (or `{"username": ...}` in the body) -> 204.

### Existing endpoints that changed

* `GET /tenants/my-organization/` adds `group: {id,name,slug} | null`; for a group admin acting in a school also
  `acting_as_group_admin: true` and `group_role`. A group admin without a valid slug gets 403.
* `GET /auth/user/` and the login response `user` add `group_memberships: [{group_id, group_name, role}]` (active
  memberships of active groups; `[]` for everyone else). Login works without `X-Org-Slug`.
* `GET /accounts/roles/` lists `group_admin` for super_admin only. `POST /accounts/users/` still cannot create one.

## Caveats

* Code that reads `request.user.profile.organization` directly (instead of `request.organization`) sees `None`
  for a group admin and fails closed (empty result). Patched: user admin list/create, audit log, my-organization.
  Remaining direct readers: report banners, notification topic subscription, student/parent self-service views.
* Anything keyed on `profile.role == 'school_admin'` literally (workflows, communications, notifications) sees
  `group_admin`; they use their own checks rather than `get_role`.
* Dashboard/report numbers use only ACTIVE schools. Chronic counts follow each school's own absence settings.
