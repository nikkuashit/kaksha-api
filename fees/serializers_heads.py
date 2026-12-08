from rest_framework import serializers

from kaksha.private_files import sign_file_url
from .models_heads import FeeHead, ReceiptTemplate


class FeeHeadSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source='get_kind_display', read_only=True)

    class Meta:
        model = FeeHead
        fields = ['id', 'name', 'code', 'kind', 'kind_display', 'description', 'gst_percent',
                  'is_refundable', 'receipt_series', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_code(self, value):
        value = value.strip().upper()
        org = getattr(self.context.get('request'), 'organization', None)
        if org is not None:
            qs = FeeHead.all_objects.filter(organization=org, code=value)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError('A fee head with this code already exists.')
        return value

    def validate_receipt_series(self, value):
        value = value.strip().upper()
        if value and not value.replace('_', '').isalnum():
            raise serializers.ValidationError('Use letters and digits only.')
        return value


class ReceiptTemplateSerializer(serializers.ModelSerializer):
    logo = serializers.ImageField(required=False, allow_null=True, write_only=True)
    logo_url = serializers.SerializerMethodField()

    class Meta:
        model = ReceiptTemplate
        fields = ['id', 'header_text', 'logo', 'logo_url', 'footer_text', 'terms',
                  'show_head_breakdown', 'numbering_prefix', 'signatory_name',
                  'signatory_title', 'updated_at']
        read_only_fields = ['id', 'updated_at']
        extra_kwargs = {'numbering_prefix': {'allow_blank': True}}  # blank -> default RCP (validator)

    def get_logo_url(self, obj):
        if not obj.pk or not obj.logo:
            return None
        return sign_file_url(self.context.get('request'), obj.logo)

    def validate_numbering_prefix(self, value):
        value = (value or '').strip().upper() or 'RCP'
        if not value.replace('_', '').isalnum():
            raise serializers.ValidationError('Use letters and digits only (max 10).')
        return value
