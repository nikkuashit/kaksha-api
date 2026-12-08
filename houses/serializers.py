from rest_framework import serializers

from academics.models import Student
from hr.models import EmployeeProfile
from tenants.mixins import ensure_same_organization
from .models import EventEntry, House, HouseEvent, HousePointEntry, StudentHouse


MAX_POINTS_PER_ENTRY = 1000


class HouseSerializer(serializers.ModelSerializer):
    house_master = serializers.PrimaryKeyRelatedField(
        queryset=EmployeeProfile.all_objects.all(), required=False, allow_null=True)
    house_master_name = serializers.SerializerMethodField()
    member_count = serializers.SerializerMethodField()
    total_points = serializers.SerializerMethodField()

    class Meta:
        model = House
        fields = ['id', 'name', 'colour', 'motto', 'house_master', 'house_master_name',
                  'member_count', 'total_points', 'is_active', 'created_at']
        read_only_fields = ['id', 'created_at']
        validators = []

    def get_house_master_name(self, obj):
        return obj.house_master.full_name if obj.house_master_id else None

    def get_member_count(self, obj):
        return obj.members.filter(student__deleted_at__isnull=True).count()

    def get_total_points(self, obj):
        return sum(e.points for e in obj.point_entries.all())

    def validate(self, attrs):
        request = self.context.get('request')
        ensure_same_organization(request, attrs.get('house_master'))
        org = getattr(request, 'organization', None)
        name = attrs.get('name', getattr(self.instance, 'name', None))
        active = attrs.get('is_active', getattr(self.instance, 'is_active', True))
        # A name is unique among ACTIVE houses; a deactivated house gives its name up.
        if org is not None and name and active:
            qs = House.all_objects.filter(organization=org, name__iexact=name, is_active=True)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({'name': 'A house with this name already exists.'})
        return attrs


class StudentHouseSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    gender = serializers.CharField(source='student.gender', read_only=True)
    section_name = serializers.SerializerMethodField()
    house_name = serializers.CharField(source='house.name', read_only=True)
    house_colour = serializers.CharField(source='house.colour', read_only=True)

    class Meta:
        model = StudentHouse
        fields = ['id', 'student', 'student_name', 'admission_number', 'gender', 'section_name',
                  'house', 'house_name', 'house_colour', 'assigned_at']
        read_only_fields = fields

    def get_section_name(self, obj):
        sec = obj.student.current_section
        return sec.full_name if sec else ''


class HousePointEntrySerializer(serializers.ModelSerializer):
    house = serializers.PrimaryKeyRelatedField(queryset=House.all_objects.all())
    house_name = serializers.CharField(source='house.name', read_only=True)
    house_colour = serializers.CharField(source='house.colour', read_only=True)
    event_name = serializers.CharField(source='event.name', read_only=True, default=None)

    class Meta:
        model = HousePointEntry
        fields = ['id', 'house', 'house_name', 'house_colour', 'points', 'reason', 'date',
                  'event', 'event_name', 'created_at']
        read_only_fields = ['id', 'event', 'created_at']

    def validate_points(self, value):
        if value == 0:
            raise serializers.ValidationError('Points cannot be zero.')
        if not -MAX_POINTS_PER_ENTRY <= value <= MAX_POINTS_PER_ENTRY:
            raise serializers.ValidationError(
                f'Points per entry must be between -{MAX_POINTS_PER_ENTRY} and {MAX_POINTS_PER_ENTRY}.')
        return value

    def validate(self, attrs):
        ensure_same_organization(self.context.get('request'), attrs.get('house'))
        house = attrs.get('house')
        if house is not None and not house.is_active:
            raise serializers.ValidationError({'house': 'This house is not active.'})
        return attrs


class EventEntrySerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    house_name = serializers.SerializerMethodField()

    class Meta:
        model = EventEntry
        fields = ['id', 'student', 'student_name', 'admission_number', 'house_name', 'position', 'remarks']
        read_only_fields = fields

    def get_house_name(self, obj):
        m = getattr(obj.student, 'house_membership', None)
        return m.house.name if m else None


class HouseEventSerializer(serializers.ModelSerializer):
    entries = EventEntrySerializer(many=True, read_only=True)
    entry_count = serializers.SerializerMethodField()

    class Meta:
        model = HouseEvent
        fields = ['id', 'name', 'event_type', 'date', 'venue', 'description', 'points_scheme',
                  'participation_points', 'results_published', 'is_active', 'entry_count', 'entries']
        read_only_fields = ['id', 'results_published', 'entries']

    def get_entry_count(self, obj):
        return obj.entries.count()

    def validate_points_scheme(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError('Must be an object of position -> points.')
        for k, v in value.items():
            if not str(k).isdigit() or int(k) < 1:
                raise serializers.ValidationError('Positions must be 1, 2, 3, ...')
            try:
                int(v)
            except (TypeError, ValueError):
                raise serializers.ValidationError('Points must be whole numbers.')
            if not -MAX_POINTS_PER_ENTRY <= int(v) <= MAX_POINTS_PER_ENTRY:
                raise serializers.ValidationError(f'Points must be within +/-{MAX_POINTS_PER_ENTRY}.')
        return {str(k): int(v) for k, v in value.items()}

    def validate_participation_points(self, value):
        if not -MAX_POINTS_PER_ENTRY <= value <= MAX_POINTS_PER_ENTRY:
            raise serializers.ValidationError(f'Points must be within +/-{MAX_POINTS_PER_ENTRY}.')
        return value
