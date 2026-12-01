from rest_framework import serializers

from .models import IDCard


class IDCardSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    section_name = serializers.SerializerMethodField()
    printed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = IDCard
        fields = [
            'id', 'student', 'student_name', 'admission_number', 'card_number', 'status',
            'issued_at', 'printed_at', 'printed_by', 'printed_by_name', 'print_count',
            'revoked_at', 'replaced_by', 'academic_year', 'section', 'section_name',
        ]
        read_only_fields = fields

    def get_section_name(self, obj):
        section = obj.section or obj.student.current_section
        return section.full_name if section else None

    def get_printed_by_name(self, obj):
        user = obj.printed_by
        return (user.get_full_name() or user.get_username()) if user else None


class IDCardStatusSerializer(serializers.ModelSerializer):
    """Minimal view for parents/students."""
    class Meta:
        model = IDCard
        fields = ['id', 'student', 'card_number', 'status', 'issued_at', 'printed_at']
        read_only_fields = fields
