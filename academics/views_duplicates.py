"""POST /academics/students/check-duplicates/ (school admin and school staff)."""
from datetime import date

from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from .duplicates import find_candidates
from .permissions import IsAdminOrStaff


class CheckDuplicatesSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100, allow_blank=True, required=False, default='')
    date_of_birth = serializers.DateField()
    parent_phone = serializers.CharField(max_length=20, required=False, allow_blank=True, default='')
    parent_email = serializers.CharField(max_length=254, required=False, allow_blank=True, default='')
    admission_number = serializers.CharField(max_length=50, required=False, allow_blank=True, default='')


class CheckDuplicatesView(APIView):
    permission_classes = [IsAdminOrStaff, IsSameTenant]

    def post(self, request):
        org = require_organization(request)
        s = CheckDuplicatesSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        candidates = find_candidates(
            org, d['first_name'], d['last_name'], d['date_of_birth'],
            d['parent_phone'], d['parent_email'], d['admission_number'],
        )
        return Response({'has_duplicates': bool(candidates), 'candidates': candidates})
