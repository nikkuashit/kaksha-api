"""
Mass edit of a field for a selection of students, with a preview first and a one-time undo.

Three kinds: ``section`` (another section of the SAME class), ``house`` and ``bus_stop``. Each kind is a small handler
with the same four steps:

* ``resolve``  - read and check the requested change once (a bad change is an error for the whole request);
* ``evaluate`` - for ONE student: what would change, or why it cannot (a row problem, shown in the preview);
* ``apply``    - change it and return (before, after), kept as the undo snapshot;
* ``undo``     - put ``before`` back, but ONLY if the student's value is still ``after`` (someone may have changed it
  since); otherwise report a conflict and leave it.

Nothing here saves a job or knows about HTTP: ``views_bulk_edit`` does that. Apply re-evaluates every row, because the
data can change between the preview and the click.
"""
from rest_framework.exceptions import PermissionDenied, ValidationError

from tenants.mixins import require_organization, scope_by_organization

MAX_STUDENTS = 500


def _label(student):
    return {'student_id': str(student.pk), 'name': student.full_name, 'admission_number': student.admission_number}


def _row(student, old, new, problem=None, skip=False, warning=None):
    return {**_label(student), 'from': old, 'to': new, 'problem': problem, 'skip': skip, 'warning': warning}


def _inactive(student):
    return None if student.status == 'active' else 'Not an active student'


# ---------------------------------------------------------------------------------------------- section
class SectionHandler:
    kind = 'section'

    def resolve(self, request, change):
        from .models import Section
        section_id = change.get('section_id')
        if not section_id:
            raise ValidationError({'change': 'Choose the section the students should move to.'})
        try:
            section = scope_by_organization(Section.objects.select_related('grade'), request,
                                            'academic_year__organization').filter(pk=section_id).first()
        except Exception:                                      # a malformed id is a client error, not a crash
            section = None
        if section is None:
            raise ValidationError({'change': 'That section was not found in this school.'})
        return section

    def describe(self, target):
        return target.full_name

    def evaluate(self, student, target):
        from .models import Student, StudentEnrollment
        problem = _inactive(student)
        current = student.current_section
        if problem is None and current is None:
            problem = 'In the class pool: assign a section from the admissions screen instead'
        if problem:
            return _row(student, current.full_name if current else '', target.full_name, problem=problem)
        if current.pk == target.pk:
            return _row(student, current.full_name, target.full_name, skip=True)
        if current.grade_id != target.grade_id:
            return _row(student, current.full_name, target.full_name,
                        problem='A different class: use promote or transfer instead')
        if not StudentEnrollment.objects.filter(student=student, is_current=True).exists():
            return _row(student, current.full_name, target.full_name, problem='No current enrollment record')
        warning = None
        roll = (student.roll_number or '').strip().lower()
        if roll and Student.objects.filter(current_section=target, roll_number__iexact=roll).exclude(pk=student.pk).exists():
            warning = f'Roll number {student.roll_number} is already used in {target.full_name}'
        return _row(student, current.full_name, target.full_name, warning=warning)

    def apply(self, student, target):
        from .models import StudentEnrollment
        enrollment = StudentEnrollment.objects.select_for_update().filter(student=student, is_current=True).first()
        before = {'section': str(student.current_section_id), 'enrollment': str(enrollment.pk),
                  'enrollment_section': str(enrollment.section_id) if enrollment.section_id else None}
        old_name = student.current_section.full_name
        enrollment.section = target
        enrollment.notes = f'{enrollment.notes}\nMoved from {old_name} to {target.full_name} (bulk edit)'.strip()
        enrollment.save()
        student.current_section = target
        student.save(update_fields=['current_section'])
        return before, {'section': str(target.pk)}

    def undo(self, student, before, after):
        from .models import Section, StudentEnrollment
        if str(student.current_section_id) != after['section']:
            return False
        old = Section.objects.filter(pk=before['section']).first()
        if old is None:
            return False
        student.current_section = old
        student.save(update_fields=['current_section'])
        enrollment = StudentEnrollment.objects.filter(pk=before['enrollment']).first()
        if enrollment is not None and str(enrollment.section_id) == after['section']:
            enrollment.section_id = before['enrollment_section']
            enrollment.save()
        return True


# ---------------------------------------------------------------------------------------------- house
class HouseHandler:
    kind = 'house'

    def resolve(self, request, change):
        from houses.models import House
        if 'house_id' not in change:
            raise ValidationError({'change': 'Choose a house, or null to take students out of their house.'})
        house_id = change['house_id']
        if house_id in (None, ''):
            return None
        try:
            house = House.all_objects.filter(pk=house_id, organization=require_organization(request), is_active=True).first()
        except Exception:
            house = None
        if house is None:
            raise ValidationError({'change': 'That house was not found in this school.'})
        return house

    def describe(self, target):
        return target.name if target else 'No house'

    @staticmethod
    def _current(student):
        from houses.models import StudentHouse
        return StudentHouse.all_objects.filter(student=student).select_related('house').first()

    def evaluate(self, student, target):
        problem = _inactive(student)
        membership = self._current(student)
        old = membership.house.name if membership else 'No house'
        new = target.name if target else 'No house'
        if problem:
            return _row(student, old, new, problem=problem)
        same = (membership.house_id == target.pk) if (membership and target) else (membership is None and target is None)
        return _row(student, old, new, skip=same)

    def apply(self, student, target):
        from houses.models import StudentHouse
        membership = self._current(student)
        before = {'house': str(membership.house_id) if membership else None}
        if target is None:
            if membership:
                membership.delete()
        else:
            StudentHouse.all_objects.update_or_create(
                student=student, defaults={'house': target, 'organization': target.organization})
        return before, {'house': str(target.pk) if target else None}

    def undo(self, student, before, after):
        from houses.models import House, StudentHouse
        membership = self._current(student)
        now = str(membership.house_id) if membership else None
        if now != after['house']:
            return False
        if before['house'] is None:
            if membership:
                membership.delete()
            return True
        house = House.all_objects.filter(pk=before['house'], is_active=True).first()
        if house is None:
            return False
        StudentHouse.all_objects.update_or_create(student=student, defaults={'house': house, 'organization': house.organization})
        return True


# ---------------------------------------------------------------------------------------------- bus stop
class BusStopHandler:
    kind = 'bus_stop'
    FIELDS = ('pickup_route', 'pickup_stop', 'drop_route', 'drop_stop')

    def resolve(self, request, change):
        from tenants.features import effective_features
        from transport.models import BusStop, Route, RouteStop
        org = require_organization(request)
        if not effective_features(org).get('transport'):
            raise PermissionDenied('The transport module is not enabled for this school.')
        given = {f: change[f] for f in self.FIELDS if f in change}
        if not any(given.get(f) for f in ('pickup_stop', 'drop_stop')):
            raise ValidationError({'change': 'Choose a pickup stop, a drop stop, or both.'})
        resolved = {}
        for field, value in given.items():
            if value in (None, ''):
                resolved[field] = None
                continue
            model = Route if field.endswith('route') else BusStop
            try:
                obj = model.all_objects.filter(pk=value, organization=org).first()
            except Exception:
                obj = None
            if obj is None:
                raise ValidationError({'change': f'{field.replace("_", " ").capitalize()} was not found in this school.'})
            resolved[field] = obj
        for side in ('pickup', 'drop'):
            route, stop = resolved.get(f'{side}_route'), resolved.get(f'{side}_stop')
            if stop is not None and route is None and f'{side}_route' in resolved:
                raise ValidationError({'change': f'Choose the {side} route for that stop.'})
            if stop is not None and route is not None and not RouteStop.objects.filter(route=route, bus_stop=stop).exists():
                raise ValidationError({'change': f'The {side} stop is not on the {side} route.'})
        return resolved

    def describe(self, target):
        parts = []
        for side in ('pickup', 'drop'):
            stop = target.get(f'{side}_stop')
            if f'{side}_stop' in target:
                parts.append(f'{side} {stop.name if stop else "none"}')
        return ', '.join(parts)

    @staticmethod
    def _assignment(student):
        from transport.models import StudentStopAssignment
        if student.academic_year_id is None:
            return None
        return (StudentStopAssignment.objects.filter(student=student, academic_year_id=student.academic_year_id)
                .select_related('pickup_stop', 'drop_stop').first())

    @staticmethod
    def _text(assignment):
        if assignment is None:
            return 'No bus'
        return f'pickup {assignment.pickup_stop.name if assignment.pickup_stop else "none"}, ' \
               f'drop {assignment.drop_stop.name if assignment.drop_stop else "none"}'

    def evaluate(self, student, target):
        problem = _inactive(student)
        if problem is None and student.academic_year_id is None:
            problem = 'The student has no academic year'
        a = self._assignment(student) if not problem else None
        new = self.describe(target)
        if problem:
            return _row(student, 'No bus', new, problem=problem)
        same = a is not None and all(getattr(a, f'{f}_id') == (target[f].pk if target[f] else None)
                                     for f in self.FIELDS if f in target)
        return _row(student, self._text(a), new, skip=same)

    def apply(self, student, target):
        from transport.models import StudentStopAssignment
        a = self._assignment(student)
        touched = [f for f in self.FIELDS if f in target]
        before = {'existed': a is not None,
                  **{f: (str(getattr(a, f'{f}_id')) if a is not None and getattr(a, f'{f}_id') else None) for f in touched}}
        if a is None:
            a = StudentStopAssignment(student=student, academic_year_id=student.academic_year_id)
        for f in touched:
            setattr(a, f, target[f])
        a.save()
        return before, {f: (str(target[f].pk) if target[f] else None) for f in touched}

    def undo(self, student, before, after):
        a = self._assignment(student)
        if a is None:
            return False
        if any((str(getattr(a, f'{f}_id')) if getattr(a, f'{f}_id') else None) != value for f, value in after.items()):
            return False
        if not before['existed']:
            a.delete()
            return True
        for f in after:
            setattr(a, f'{f}_id', before[f])
        a.save()
        return True


HANDLERS = {h.kind: h for h in (SectionHandler(), HouseHandler(), BusStopHandler())}


def handler_for(kind):
    try:
        return HANDLERS[kind]
    except (KeyError, TypeError):
        raise ValidationError({'change': 'Choose what to change: section, house or bus_stop.'})


def students_for(request, ids):
    """({id: Student} of the school, active only in the sense of not deleted). Unknown ids are simply absent."""
    from .models import Student
    qs = scope_by_organization(Student.objects.select_related('current_section__grade'), request).filter(pk__in=ids)
    return {str(s.pk): s for s in qs}


def clean_ids(raw):
    import uuid
    if not isinstance(raw, list) or not raw:
        raise ValidationError({'student_ids': 'Select at least one student.'})
    out, seen = [], set()
    for value in raw:
        try:
            key = str(uuid.UUID(str(value)))
        except (ValueError, AttributeError):
            raise ValidationError({'student_ids': 'One of the selected ids is not valid.'})
        if key not in seen:
            seen.add(key)
            out.append(key)
    if len(out) > MAX_STUDENTS:
        raise ValidationError({'student_ids': f'Select at most {MAX_STUDENTS} students at a time.'})
    return out
