"""Serializers for the nurse module (screenings, visit updates, dashboard rows)."""
from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from .models import SCREENING_RESULTS, SCREENING_TYPES, HealthScreening
from .serializers import SickBayVisitSerializer, _clean  # noqa: F401


class HealthScreeningSerializer(serializers.ModelSerializer):
    screening_type = serializers.ChoiceField(choices=SCREENING_TYPES)
    result = serializers.ChoiceField(choices=SCREENING_RESULTS, required=False)
    result_note = _clean(300)
    bmi = serializers.SerializerMethodField()

    class Meta:
        model = HealthScreening
        fields = ('id', 'screening_type', 'screened_on', 'result', 'result_note',
                  'height_cm', 'weight_kg', 'bmi', 'created_at')
        read_only_fields = ('id', 'created_at')

    def get_bmi(self, obj):
        if obj.height_cm and obj.weight_kg and obj.height_cm > 0:
            m = Decimal(obj.height_cm) / Decimal(100)
            return float((Decimal(obj.weight_kg) / (m * m)).quantize(Decimal('0.1')))
        return None

    def validate_screened_on(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError('Cannot be in the future.')
        return value

    def validate_height_cm(self, value):
        if value is not None and not (Decimal('20') <= value <= Decimal('250')):
            raise serializers.ValidationError('Height must be between 20 and 250 cm.')
        return value

    def validate_weight_kg(self, value):
        if value is not None and not (Decimal('2') <= value <= Decimal('250')):
            raise serializers.ValidationError('Weight must be between 2 and 250 kg.')
        return value


class VisitUpdateSerializer(serializers.Serializer):
    """PATCH of a sick-bay visit: only the follow-up facts may change."""
    action_taken = _clean(300)
    parent_informed = serializers.BooleanField(required=False)

    def validate(self, attrs):
        unknown = set(getattr(self, 'initial_data', {}).keys()) - set(self.fields.keys())
        if unknown:
            raise serializers.ValidationError({k: 'This field cannot be changed.' for k in sorted(unknown)})
        return attrs
