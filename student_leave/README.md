# student_leave

Parents tell the school in advance that their child will be away; the class teacher (or the school office)
approves or rejects. An **approved** request is what the notification hub uses to tell "child absent, leave on
record" (`child_absent_with_leave_info`, informational, never a call) from "child absent, no leave"
(`child_absent_no_leave`, severity 5, voice call). Employee leave stays in `hr.LeaveRequest`; nothing here reuses it.

## Model

`StudentLeaveRequest` (tenant scoped, soft delete via `deleted_at`/`deleted_by`; `objects` hides deleted rows,
`all_objects` does not):

| Field | Notes |
|---|---|
| `student`, `requested_by` (user), `guardian` (`academics.Parent`, empty when the office recorded it) | |
| `from_date`, `to_date` | inclusive, `to >= from` (DB check constraint too) |
| `reason_type` | sick, family_event, travel, religious, other |
| `reason` | plain text, tags and control characters stripped, max 500; required for `other` |
| `attachment` | optional medical note: pdf/jpg/png/webp, max 5 MB, content sniffed against the extension, random file name, private storage + signed URL |
| `half_day`, `session` | only for a single date; `session` is morning or afternoon |
| `status` | pending, approved, rejected, cancelled |
| `decided_by`, `decided_at`, `decision_note` (max 300) | |

Limits (`student_leave/services.py`): at most 30 days per request, start no more than 7 days in the past and no
more than 365 days ahead.

## Endpoints (`/student-leave/`)

| Endpoint | Who | Notes |
|---|---|---|
| `GET requests/` | parent (own children), class teacher (own sections), school admin (all) | filters `status` (comma list), `student`, `section`, `date_from`, `date_to` (overlap), `page`, `page_size` |
| `POST requests/` | parent (own children), school admin (any student, "on behalf") | multipart or JSON. Other child/other school: 404. Overlap with an active request: 400. Identical dates and half-day setting: returns the existing request (200, `merged: true`) |
| `GET requests/<id>/` | as list | not visible: 404 |
| `PATCH requests/<id>/` | parent | body must be exactly `{"status": "cancelled"}`; pending any time, approved only while `from_date` is in the future |
| `DELETE requests/<id>/` | school admin | soft delete |
| `POST requests/<id>/approve/`, `reject/` | class teacher of the student's section, school admin | body `{"note": "..."}` optional; only pending requests (else 400) |
| `GET requests/pending-count/` | teacher, admin | `{"count": n}` in the caller's scope |
| `GET parent/children-summary/` | parent | per child: up to 5 upcoming pending/approved requests + `pending_count` |

Everything else (student, driver, accountant, clerk, nurse, counsellor) gets 403. A read-only group viewer can
read but never write. "Class teacher" = `Section.class_teacher` or a `ClassTeacher` row for the student's current
section. Parents are resolved with `academics.views.parent_children_for_request` (portal access on, link not
ended, child active and not deleted, same school). Both guardians of a child see each other's requests.

## Attendance and the hub

* `services.leave_covers(student, day)` is the single answer to "approved leave on this day?" (a half day counts).
  `covered_student_ids(org, day, ids)` does it for many students in one query.
* **It never changes attendance marks.** `academics.attendance_modes.derive_day_status`, the absentee and chronic
  reports are untouched: an honest absence stays an absence until the teacher chooses Excused. The roster payloads
  gain an additive `on_leave` boolean: `GET /academics/attendance/by-class/` (each student),
  `/attendance/period-roster/` (each student) and `/attendance/absentees/` (each row), so the screens can show
  an "On approved leave" chip.
* `apps.ready()` calls `notifications.hub.leave.register_leave_checker(approved_leave_checker)` (idempotent).
  The hub calls `checker(student, day)`; pending, rejected, cancelled and deleted requests do not count.
  With the hub off nothing calls the checker, so behaviour is unchanged.
* Notices use `notifications.push.notify_and_push` (in-app row + push when configured): the class teacher(s) when a
  request is submitted, the child's guardians when it is approved or rejected. They never contain the reason or the
  decision note and can never fail the request.

## Audit

`tenants.audit.record_audit` with actions `student_leave_create|approve|reject|cancel|delete`. `extra` holds ids,
dates, status, reason category and the half-day flag only: no reason text, decision note, names or file. The model's
`__str__` is "Student leave request <id>" for the same reason. The model is deliberately not in the generic audit
`REGISTRY` (it would store field diffs).

## Tests

`tests/student_leave/`: permissions matrix, guardian scoping, validation and overlap, decisions and cancel rules,
attachments, soft delete, pending count, summary, `leave_covers`, hub checker (approved / pending / none),
roster `on_leave`, audit without PII, flat query counts.
