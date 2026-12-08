import uuid

from django.db import IntegrityError, transaction
from rest_framework import filters, serializers as drf_serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from academics.models import Student
from accounts.permissions import (
    IsSchoolAdmin, IsSchoolAdminOrReadOnly, IsStaffOrAdmin, get_role,
)
from fees.access import linked_students
from tenants.mixins import TenantScopedViewSetMixin, require_organization, scope_by_organization

from . import services
from .models import EventEntry, House, HouseEvent, HousePointEntry, StudentHouse
from .serializers import (
    HouseEventSerializer, HousePointEntrySerializer, HouseSerializer, StudentHouseSerializer,
)


def _bool_param(value, name):
    """Parse a boolean the way DRF's BooleanField does ('f', 'off', 'no', '0', ... are False);
    anything else that is not a boolean is a 400, never silently 'true' or 'false'."""
    try:
        return drf_serializers.BooleanField().to_internal_value(value)
    except drf_serializers.ValidationError:
        raise drf_serializers.ValidationError({name: 'Must be a valid boolean.'})


def _body(request):
    """The JSON body as a mapping (a list / string body is a 400, not a crash)."""
    if not hasattr(request.data, 'get'):
        raise drf_serializers.ValidationError({'error': 'Send a JSON object.'})
    return request.data


def _id_list(value, name):
    """A list of id strings (missing / null = empty). Anything else is a 400."""
    if value in (None, ''):
        return []
    if not isinstance(value, (list, tuple)) or not all(isinstance(i, (str, uuid.UUID)) for i in value):
        raise drf_serializers.ValidationError({name: 'Must be a list of ids.'})
    return [i for i in value if i]


def _students_in_school(request, ids, name='students'):
    """Students of this school (not deleted) among ``ids``; list of Student."""
    org = require_organization(request)
    ids = _id_list(ids, name)
    return list(Student.objects.filter(pk__in=ids, organization=org))


class HouseViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    queryset = House.objects.select_related('house_master__user').prefetch_related('point_entries', 'members')
    serializer_class = HouseSerializer
    permission_classes = [IsSchoolAdminOrReadOnly]
    filter_backends = [filters.OrderingFilter]
    ordering = ['name']

    def get_queryset(self):
        qs = super().get_queryset()
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=_bool_param(is_active, 'is_active'))
        return qs

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                super().perform_create(serializer)  # stamps the school
        except IntegrityError:
            raise drf_serializers.ValidationError({'name': 'A house with this name already exists.'})

    def perform_update(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise drf_serializers.ValidationError({'name': 'A house with this name already exists.'})

    def _members_block(self, request, house):
        """Deactivating a house with members needs a decision: ``reassign_to=<house id>`` moves them,
        ``unassign=true`` clears their house. Returns an error Response, or None when it can go ahead."""
        count = house.members.filter(student__deleted_at__isnull=True).count()
        if not count:
            return None
        src = request.query_params if request.method == 'DELETE' else _body(request)
        reassign_to = src.get('reassign_to') or request.query_params.get('reassign_to')
        raw_unassign = src.get('unassign') or request.query_params.get('unassign')
        unassign = bool(raw_unassign) and _bool_param(raw_unassign, 'unassign')
        if reassign_to:
            try:
                uuid.UUID(str(reassign_to))
            except ValueError:
                return Response({'error': 'reassign_to must be a house id.'}, status=status.HTTP_400_BAD_REQUEST)
            target = House.objects.filter(pk=reassign_to, organization=house.organization, is_active=True).exclude(
                pk=house.pk).first()
            if target is None:
                return Response({'error': 'reassign_to must be another active house of this school.'},
                                status=status.HTTP_400_BAD_REQUEST)
            house.members.update(house=target)  # live and soft-deleted members move together
            return None
        if unassign:
            house.members.all().delete()
            return None
        return Response(
            {'code': 'house_has_members', 'member_count': count,
             'error': f'This house has {count} member(s). Pass reassign_to=<other house id> to move them, '
                      f'or unassign=true to clear their house, then deactivate again.'},
            status=status.HTTP_409_CONFLICT)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        house = self.get_object()
        active = _body(request).get('is_active')
        if active is not None and _bool_param(active, 'is_active') is False and house.is_active:
            blocked = self._members_block(request, house)
            if blocked is not None:
                return blocked
        return super().update(request, *args, **kwargs)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        house = self.get_object()
        blocked = self._members_block(request, house) if house.is_active else None
        if blocked is not None:
            return blocked
        house.is_active = False
        house.save(update_fields=['is_active', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=['get'])
    def leaderboard(self, request):
        """Ranked houses. Readable by every signed-in role of the school."""
        org = require_organization(request)
        rows = services.leaderboard(org, request.query_params.get('from_date'), request.query_params.get('to_date'))
        return Response({'results': rows})

    @action(detail=False, methods=['get'])
    def my(self, request):
        """The house + points of the signed-in student / the parent's children."""
        org = require_organization(request)
        if get_role(request.user) not in ('parent', 'student'):
            return Response({'children': [], 'leaderboard': services.leaderboard(org)})
        board = services.leaderboard(org)
        by_id = {r['id']: r for r in board}
        children = []
        for s in linked_students(request.user).filter(organization=org):
            membership = StudentHouse.all_objects.filter(student=s).select_related('house').first()
            row = by_id.get(str(membership.house_id)) if membership else None
            recent = []
            if membership:
                recent = list(HousePointEntry.all_objects.filter(house=membership.house).order_by(
                    '-date', '-created_at').values('points', 'reason', 'date')[:5])
            children.append({
                'student': str(s.pk), 'student_name': s.full_name,
                'house': None if membership is None else {
                    'id': str(membership.house_id), 'name': membership.house.name,
                    'colour': membership.house.colour, 'motto': membership.house.motto,
                    'points': row['points'] if row else 0, 'rank': row['rank'] if row else None,
                },
                'recent_points': recent,
            })
        return Response({'children': children, 'leaderboard': board})

    @action(detail=True, methods=['get'], permission_classes=[IsStaffOrAdmin])
    def members(self, request, pk=None):
        house = self.get_object()
        qs = StudentHouse.all_objects.filter(house=house, student__deleted_at__isnull=True).select_related(
            'student', 'student__current_section', 'house').order_by('student__first_name')
        return Response(StudentHouseSerializer(qs, many=True).data)


class StudentHouseViewSet(TenantScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Membership list plus bulk / automatic assignment (admin)."""
    queryset = StudentHouse.objects.select_related('student', 'student__current_section__grade', 'house')
    serializer_class = StudentHouseSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter]
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number']

    def get_queryset(self):
        qs = super().get_queryset().filter(student__deleted_at__isnull=True)
        p = self.request.query_params
        if p.get('house'):
            qs = qs.filter(house_id=p['house'])
        if p.get('student'):
            qs = qs.filter(student_id=p['student'])
        if p.get('section'):
            qs = qs.filter(student__current_section_id=p['section'])
        if p.get('grade'):
            qs = qs.filter(student__current_section__grade_id=p['grade'])
        return qs

    @action(detail=False, methods=['get'])
    def unassigned(self, request):
        org = require_organization(request)
        p = request.query_params
        qs = Student.objects.filter(organization=org, status='active', house_membership__isnull=True)
        if p.get('section'):
            qs = qs.filter(current_section_id=p['section'])
        if p.get('grade'):
            qs = qs.filter(current_section__grade_id=p['grade'])
        qs = qs.select_related('current_section')
        return Response({'count': qs.count(), 'results': [
            {'id': str(s.pk), 'full_name': s.full_name, 'admission_number': s.admission_number,
             'gender': s.gender, 'section_name': s.current_section.full_name if s.current_section else ''}
            for s in qs[:500]]})

    def _house(self, request, house_id):
        org = require_organization(request)
        return House.all_objects.filter(pk=house_id, organization=org, is_active=True).first() \
            if house_id else None

    @action(detail=False, methods=['post'], permission_classes=[IsSchoolAdmin])
    def assign(self, request):
        """Bulk assign: {"house": uuid, "students": [uuid, ...]} (moves students already in a house)."""
        data = _body(request)
        house_id = data.get('house')
        if house_id is not None and not isinstance(house_id, (str, uuid.UUID)):
            raise drf_serializers.ValidationError({'house': 'Must be a house id.'})
        requested = _id_list(data.get('students'), 'students')
        house = self._house(request, house_id)
        if house is None:
            return Response({'error': 'House not found'}, status=status.HTTP_404_NOT_FOUND)
        students = _students_in_school(request, requested)
        with transaction.atomic():
            for s in students:
                StudentHouse.all_objects.update_or_create(
                    student=s, defaults={'house': house, 'organization': house.organization})
        return Response({'assigned': len(students), 'requested': len(requested)})

    @action(detail=False, methods=['post'], permission_classes=[IsSchoolAdmin])
    def unassign(self, request):
        org = require_organization(request)
        ids = _id_list(_body(request).get('students'), 'students')
        n, _ = StudentHouse.all_objects.filter(organization=org, student_id__in=ids).delete()
        return Response({'unassigned': n})

    @action(detail=False, methods=['post'], permission_classes=[IsSchoolAdmin])
    def auto_assign(self, request):
        """
        Randomly but evenly spread UNASSIGNED active students over the houses.
        {"grade"?, "section"?, "houses"?: [uuid] (default all active), "by_gender"?: true,
         "seed"?: int, "preview"?: false}
        """
        org = require_organization(request)
        d = _body(request)
        house_ids = _id_list(d.get('houses'), 'houses')
        seed = d.get('seed')
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, (int, str))):
            raise drf_serializers.ValidationError({'seed': 'Must be a whole number or text.'})
        for key in ('grade', 'section'):
            if d.get(key) is not None and not isinstance(d.get(key), (str, uuid.UUID)):
                raise drf_serializers.ValidationError({key: 'Must be an id.'})
        houses = House.all_objects.filter(organization=org, is_active=True)
        if house_ids:
            houses = houses.filter(pk__in=house_ids)
        houses = list(houses)
        if not houses:
            return Response({'error': 'Create at least one house first.'}, status=status.HTTP_400_BAD_REQUEST)
        students = Student.objects.filter(organization=org, status='active', house_membership__isnull=True)
        if d.get('section'):
            students = students.filter(current_section_id=d['section'])
        if d.get('grade'):
            students = students.filter(current_section__grade_id=d['grade'])
        plan = services.auto_assign(org, students, houses, seed=seed,
                                    by_gender=d.get('by_gender', True) in (True, 'true', 'True', 1, '1'))
        tally = {h.name: 0 for h in houses}
        for _, h in plan:
            tally[h.name] += 1
        preview = d.get('preview') in (True, 'true', 'True', 1, '1')
        if not preview:
            with transaction.atomic():
                for s, h in plan:
                    StudentHouse.all_objects.update_or_create(
                        student=s, defaults={'house': h, 'organization': org})
        return Response({'assigned': 0 if preview else len(plan), 'preview': preview, 'distribution': tally})


class HousePointViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """Points ledger. Rows created by publishing an event are managed through the event."""
    queryset = HousePointEntry.objects.select_related('house', 'event')
    serializer_class = HousePointEntrySerializer
    permission_classes = [IsStaffOrAdmin]
    http_method_names = ['get', 'post', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params
        if p.get('house'):
            qs = qs.filter(house_id=p['house'])
        if p.get('from_date'):
            qs = qs.filter(date__gte=p['from_date'])
        if p.get('to_date'):
            qs = qs.filter(date__lte=p['to_date'])
        return qs

    def perform_create(self, serializer):
        serializer.save(organization=require_organization(self.request),
                        awarded_by=getattr(self.request.user, 'profile', None))

    def destroy(self, request, *args, **kwargs):
        entry = self.get_object()
        if entry.event_id:
            return Response({'error': 'This entry comes from an event result; republish the event instead.'},
                            status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)


class HouseEventViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    queryset = HouseEvent.objects.prefetch_related('entries__student__house_membership__house')
    serializer_class = HouseEventSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter]
    search_fields = ['name', 'venue']

    def destroy(self, request, *args, **kwargs):
        ev = self.get_object()
        ev.is_active = False
        ev.save(update_fields=['is_active', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == 'list' and self.request.query_params.get('include_inactive') != 'true':
            qs = qs.filter(is_active=True)
        return qs

    @action(detail=True, methods=['post'])
    def add_participants(self, request, pk=None):
        event = self.get_object()
        if not event.is_active:
            return Response({'error': 'This event is not active.'}, status=status.HTTP_400_BAD_REQUEST)
        students = _students_in_school(request, _body(request).get('students'))
        added = 0
        for s in students:
            _, created = EventEntry.objects.get_or_create(event=event, student=s)
            added += int(created)
        return Response({'added': added})

    @action(detail=True, methods=['post'])
    def remove_participants(self, request, pk=None):
        event = self.get_object()
        n, _ = event.entries.filter(student_id__in=_id_list(_body(request).get('students'), 'students')).delete()
        return Response({'removed': n})

    @action(detail=True, methods=['post'])
    def publish_results(self, request, pk=None):
        """
        {"results": [{"student": uuid, "position": 1}, ...]} (optional; entries not listed
        keep their position) then house points are (re)awarded.
        """
        event = self.get_object()
        if not event.is_active:
            return Response({'error': 'This event is not active.'}, status=status.HTTP_400_BAD_REQUEST)
        results = _body(request).get('results') or []
        if not isinstance(results, list) or not all(isinstance(r, dict) for r in results):
            return Response({'error': 'results must be a list of {student, position}.'},
                            status=status.HTTP_400_BAD_REQUEST)
        for r in results:
            try:
                uuid.UUID(str(r.get('student')))
            except ValueError:
                return Response({'error': 'Each result needs a valid student id.'},
                                status=status.HTTP_400_BAD_REQUEST)
            pos = r.get('position')
            if pos in (None, ''):
                continue
            try:
                pos = int(pos)
            except (TypeError, ValueError):
                return Response({'error': 'Position must be a whole number.'}, status=status.HTTP_400_BAD_REQUEST)
            if pos < 1:
                return Response({'error': 'Position must be 1 or more.'}, status=status.HTTP_400_BAD_REQUEST)
        updated = 0
        for r in results:
            entry = event.entries.filter(student_id=r.get('student')).first()
            if entry is None:
                continue
            pos = r.get('position')
            entry.position = int(pos) if pos not in (None, '') else None
            entry.save(update_fields=['position'])
            updated += 1
        summary = services.publish_results(event, getattr(request.user, 'profile', None))
        return Response({**summary, 'positions_updated': updated})
