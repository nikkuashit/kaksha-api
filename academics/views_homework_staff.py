"""
Staff (teacher / admin) homework management.

    GET    homework/                                          list (teacher: own sections/subjects)
    POST   homework/                                          create
    GET    homework/options/                                  the section+subject pairs I may assign to
    GET    homework/<id>/                                     detail with counts
    PATCH  homework/<id>/                                     creator or admin only
    DELETE homework/<id>/                                     creator or admin only (see below)
    GET    homework/<id>/submissions/                         class roster with status per student
    POST   homework/<id>/submissions/<sid>/grade/             homework's teacher or admin

Rules
- Roles: school_staff and school_admin (super_admin inside a chosen school). Students and parents get 403.
- A teacher "teaches" a section+subject through SubjectTeacher, and a class teacher
  (ClassTeacher / Section.class_teacher) may assign any subject to their section.
- Delete: with no submitted work the row is deleted (204). Once students have submitted
  (status submitted/late) it is archived instead (is_active=False, 200) so their work is kept.
  Archived homework is hidden from every staff endpoint.
- Status filter: open = active and due today or later; closed = due date passed.
- Section and subject cannot be changed after creation (delete and recreate instead).
- The model has no allow_late flag, so none is offered; a late hand-in is recorded as 'late'.
"""
from kaksha.private_files import sign_file_url
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Exists, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from accounts.permissions import IsStaffOrAdmin, is_school_admin
from tenants.mixins import TenantScopedViewSetMixin, require_organization

from .models import (
    ClassTeacher, Homework, HomeworkSubmission, Section, Student, StudentParent, SubjectTeacher,
)
from .serializers_homework_staff import GradeSerializer, HomeworkSerializer, HomeworkWriteSerializer

SUBMITTED = ('submitted', 'late_submission')


def _profile(request):
    return getattr(request.user, 'profile', None)


def _class_section_ids(profile):
    ids = set(ClassTeacher.objects.filter(teacher=profile).values_list('section_id', flat=True))
    ids |= set(Section.objects.filter(class_teacher=profile).values_list('pk', flat=True))
    return ids


def can_teach(profile, section_id, subject_id):
    if profile is None:
        return False
    if SubjectTeacher.objects.filter(teacher=profile, is_active=True,
                                     section_id=section_id, subject_id=subject_id).exists():
        return True
    return section_id in _class_section_ids(profile)


def _annotate_counts(qs):
    students = (Student.all_objects.filter(current_section=OuterRef('section'), status='active', deleted_at__isnull=True)
                .order_by().values('current_section').annotate(c=Count('pk')).values('c'))
    submitted = (HomeworkSubmission.objects.filter(homework=OuterRef('pk'), status__in=SUBMITTED,
                                                      student__current_section=OuterRef('section'),
                                                      student__status='active')
                 .order_by().values('homework').annotate(c=Count('pk')).values('c'))
    graded = (HomeworkSubmission.objects.filter(homework=OuterRef('pk'), status__in=SUBMITTED,
                                                marks_obtained__isnull=False,
                                                student__current_section=OuterRef('section'),
                                                student__status='active')
              .order_by().values('homework').annotate(c=Count('pk')).values('c'))
    zero = lambda sq: Coalesce(Subquery(sq, output_field=IntegerField()), 0)  # noqa: E731
    return qs.annotate(total_students=zero(students), submitted_count=zero(submitted), graded_count=zero(graded))


class StaffHomeworkViewSet(TenantScopedViewSetMixin, viewsets.GenericViewSet):
    queryset = Homework.objects.all()
    permission_classes = [IsStaffOrAdmin]
    serializer_class = HomeworkSerializer
    tenant_lookup = 'section__academic_year__organization'
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    # ---- helpers ---------------------------------------------------------
    def get_queryset(self):
        qs = super().get_queryset().filter(is_active=True).select_related(
            'subject', 'section__grade', 'teacher__user')
        return _annotate_counts(qs)

    def _is_admin(self):
        return is_school_admin(self.request.user)

    def _visible_to_me(self, qs):
        """Teachers see homework for the sections/subjects they teach (or created)."""
        if self._is_admin():
            return qs
        profile = _profile(self.request)
        if profile is None:
            return qs.none()
        taught = SubjectTeacher.objects.filter(teacher=profile, is_active=True,
                                               section=OuterRef('section'), subject=OuterRef('subject'))
        return qs.annotate(_taught=Exists(taught)).filter(
            Q(_taught=True) | Q(teacher=profile) | Q(section_id__in=_class_section_ids(profile)))

    def _get(self, pk):
        try:
            return self.get_queryset().get(pk=pk)
        except (Homework.DoesNotExist, DjangoValidationError, ValueError):
            raise NotFound('Homework not found.')

    def _check_read(self, hw):
        if self._is_admin():
            return
        profile = _profile(self.request)
        if not (hw.teacher_id == (profile.pk if profile else None) or can_teach(profile, hw.section_id, hw.subject_id)):
            raise PermissionDenied('You do not teach this section and subject.')

    def _check_owner(self, hw):
        if self._is_admin():
            return
        profile = _profile(self.request)
        if profile is None or hw.teacher_id != profile.pk:
            raise PermissionDenied('Only the teacher who assigned this homework can change it.')

    def _ctx(self):
        return {'request': self.request, 'is_admin': self._is_admin(),
                'organization': getattr(self.request, 'organization', None)}

    def _out(self, hw):
        return HomeworkSerializer(self._get(hw.pk), context=self._ctx()).data

    # ---- list / create ---------------------------------------------------
    def list(self, request):
        qs = self._visible_to_me(self.get_queryset())
        p = request.query_params
        if p.get('section'):
            qs = qs.filter(section_id=p['section'])
        if p.get('subject'):
            qs = qs.filter(subject_id=p['subject'])
        today = timezone.localdate()
        if p.get('status') == 'open':
            qs = qs.filter(due_date__gte=today)
        elif p.get('status') == 'closed':
            qs = qs.filter(due_date__lt=today)
        if p.get('date_from'):
            qs = qs.filter(due_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(due_date__lte=p['date_to'])
        if p.get('search'):
            s = p['search'].strip()
            qs = qs.filter(Q(title__icontains=s) | Q(description__icontains=s) | Q(subject__name__icontains=s))
        qs = qs.order_by('-due_date', '-created_at')
        try:
            page = self.paginate_queryset(qs)
        except Exception:
            raise NotFound('Invalid page.')
        data = HomeworkSerializer(page, many=True, context=self._ctx()).data
        return self.get_paginated_response(data)

    def create(self, request):
        org = require_organization(request)
        ser = HomeworkWriteSerializer(data=request.data, context=self._ctx())
        ser.is_valid(raise_exception=True)
        section, subject = ser.validated_data['section'], ser.validated_data['subject']
        profile = _profile(request)
        if not self._is_admin() and not can_teach(profile, section.pk, subject.pk):
            raise PermissionDenied('You can only assign homework for a section and subject you teach.')
        data = dict(ser.validated_data)
        data.pop('remove_attachment', None)
        data.setdefault('assigned_date', timezone.localdate())
        hw = Homework.objects.create(academic_year=section.academic_year, teacher=profile, **data)
        self._notify(hw, org)
        return Response(self._out(hw), status=status.HTTP_201_CREATED)

    def _notify(self, hw, org):
        """Tell the section's students and their parents. Never breaks the request."""
        try:
            from notifications.push import notify_and_push
            students = Student.objects.filter(organization=org, current_section=hw.section, status='active')
            ids = set(students.filter(user_profile__isnull=False).values_list('user_profile__user_id', flat=True))
            from .models_safety import relationship_active_q
            ids |= set(StudentParent.objects.filter(
                relationship_active_q(), portal_access=True, parent__deleted_at__isnull=True,
                student__in=students, parent__organization=org, parent__is_active=True,
                parent__user_profile__isnull=False,
            ).values_list('parent__user_profile__user_id', flat=True))
            if ids:
                notify_and_push(
                    list(ids), org, f'New homework: {hw.subject.name}',
                    f'{hw.title} - due {hw.due_date:%d %b %Y}',
                    event_type='homework_assigned', related_model='academics.Homework',
                    related_object_id=hw.pk, data={'section_id': str(hw.section_id)},
                )
        except Exception:
            import logging
            logging.getLogger(__name__).exception('homework notification failed')

    # ---- options ---------------------------------------------------------
    @action(detail=False, methods=['get'], url_path='options')
    def options(self, request):
        org = require_organization(request)
        if self._is_admin():
            secs = Section.objects.filter(academic_year__organization=org, academic_year__is_current=True,
                                          is_active=True)
            sections = [(s, None) for s in secs.select_related('grade')]
            from .models import Subject
            subjects = list(Subject.all_objects.filter(organization=org, is_active=True))
            return Response({
                'sections': [{'id': str(s.pk), 'name': s.full_name, 'subject_ids': [str(x.pk) for x in subjects]}
                             for s, _ in sections],
                'subjects': [{'id': str(x.pk), 'name': x.name} for x in subjects],
            })
        profile = _profile(request)
        sts = (SubjectTeacher.objects.filter(teacher=profile, is_active=True,
                                             section__academic_year__organization=org)
               .select_related('section__grade', 'subject'))
        sections, subjects = {}, {}
        for st in sts:
            e = sections.setdefault(str(st.section_id), {'id': str(st.section_id), 'name': st.section.full_name,
                                                         'subject_ids': []})
            e['subject_ids'].append(str(st.subject_id))
            subjects[str(st.subject_id)] = {'id': str(st.subject_id), 'name': st.subject.name}
        extra = _class_section_ids(profile)
        if extra:
            from .models import Subject
            all_subjects = list(Subject.all_objects.filter(organization=org, is_active=True))
            for s in Section.objects.filter(pk__in=extra, academic_year__organization=org).select_related('grade'):
                e = sections.setdefault(str(s.pk), {'id': str(s.pk), 'name': s.full_name, 'subject_ids': []})
                e['subject_ids'] = [str(x.pk) for x in all_subjects]
                for x in all_subjects:
                    subjects[str(x.pk)] = {'id': str(x.pk), 'name': x.name}
        return Response({'sections': list(sections.values()), 'subjects': list(subjects.values())})

    # ---- detail ----------------------------------------------------------
    def retrieve(self, request, pk=None):
        hw = self._get(pk)
        self._check_read(hw)
        return Response(HomeworkSerializer(hw, context=self._ctx()).data)

    def partial_update(self, request, pk=None):
        hw = self._get(pk)
        self._check_owner(hw)
        ser = HomeworkWriteSerializer(hw, data=request.data, partial=True, context=self._ctx())
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        if data.pop('remove_attachment', False) and 'attachment' not in data:
            data['attachment'] = None
        if 'attachment' in data and hw.attachment:
            hw.attachment.delete(save=False)
        for k, v in data.items():
            setattr(hw, k, v)
        hw.save()
        return Response(self._out(hw))

    def destroy(self, request, pk=None):
        hw = self._get(pk)
        self._check_owner(hw)
        if hw.submissions.filter(status__in=SUBMITTED).exists():
            hw.is_active = False
            hw.save(update_fields=['is_active', 'updated_at'])
            return Response({'detail': 'Students have submitted work, so this homework was archived instead of deleted.',
                             'archived': True})
        hw.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ---- roster ----------------------------------------------------------
    @action(detail=True, methods=['get'], url_path='submissions')
    def submissions(self, request, pk=None):
        hw = self._get(pk)
        self._check_read(hw)
        org = require_organization(request)
        students = list(Student.objects.filter(organization=org, current_section=hw.section_id, status='active'))
        subs = {s.student_id: s for s in HomeworkSubmission.objects.filter(homework=hw)}

        def key(s):
            r = s.roll_number or ''
            return (0, int(r), s.first_name) if r.isdigit() else (1, 0, f'{r}{s.first_name}{s.last_name}')
        students.sort(key=key)
        rows, counts = [], {'submitted': 0, 'late': 0, 'not_submitted': 0, 'graded': 0}
        for st in students:
            sub = subs.get(st.pk)
            if sub and sub.status == 'submitted':
                state = 'submitted'
            elif sub and sub.status == 'late_submission':
                state = 'late'
            else:
                state = 'not_submitted'
            counts[state] += 1
            graded = bool(sub and state != 'not_submitted' and sub.marks_obtained is not None)
            counts['graded'] += graded
            rows.append({
                'student_id': str(st.pk),
                'name': f'{st.first_name} {st.last_name}'.strip(),
                'roll_number': st.roll_number or '',
                'admission_number': st.admission_number,
                'status': state,
                'submission_id': str(sub.pk) if sub else None,
                'submitted_at': sub.submitted_at if sub and state != 'not_submitted' else None,
                'file_url': sign_file_url(request, sub.submission_file) if sub and sub.submission_file else None,
                'submission_text': sub.submission_text if sub else '',
                'marks_obtained': sub.marks_obtained if graded else None,
                'max_marks': sub.max_marks if graded else None,
                'teacher_feedback': sub.teacher_feedback if sub else '',
                'graded_at': sub.graded_at if sub else None,
            })
        summary = {'total': len(students), **counts, 'submitted_total': counts['submitted'] + counts['late']}
        return Response({'homework': HomeworkSerializer(hw, context=self._ctx()).data,
                         'summary': summary, 'students': rows})

    @action(detail=True, methods=['post'], url_path=r'submissions/(?P<submission_id>[^/.]+)/grade')
    def grade(self, request, pk=None, submission_id=None):
        hw = self._get(pk)
        self._check_owner(hw)  # the homework's teacher, or an admin
        try:
            sub = HomeworkSubmission.objects.select_related('student').get(pk=submission_id, homework=hw)
        except (HomeworkSubmission.DoesNotExist, DjangoValidationError, ValueError):
            raise NotFound('Submission not found.')
        if sub.status not in SUBMITTED:
            return Response({'detail': 'This student has not submitted yet.'}, status=status.HTTP_400_BAD_REQUEST)
        ser = GradeSerializer(data=request.data, context={'submission': sub})
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        sub.marks_obtained, sub.max_marks = d['marks_obtained'], d['max_marks']
        sub.teacher_feedback = d.get('teacher_feedback', '')
        sub.graded_at, sub.graded_by = timezone.now(), _profile(request)
        sub.save(update_fields=['marks_obtained', 'max_marks', 'teacher_feedback', 'graded_at', 'graded_by', 'updated_at'])
        return Response({'submission_id': str(sub.pk), 'marks_obtained': sub.marks_obtained, 'max_marks': sub.max_marks,
                         'teacher_feedback': sub.teacher_feedback, 'graded_at': sub.graded_at})
