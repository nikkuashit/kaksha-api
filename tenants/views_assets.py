"""School identity assets: logo / cover and signing authorities (tenants/IDENTITY_ASSETS.md).

Logo and cover are intentionally PUBLIC (login page). Signatures are private: only ever
exposed as signed, short-lived URLs to school admins.
"""
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import SCHOOL_ADMIN, SUPER_ADMIN, get_role
from kaksha import image_upload as iu
from kaksha import theme_color as tc
from kaksha.private_files import sign_file_url

from .audit import record_audit
from .models import OrganizationBranding, SchoolAuthority
from .mixins import require_organization
from .permissions import IsSameTenant
from .serializers_assets import SchoolAuthoritySerializer

_TRUE = (True, 1, '1', 'true', 'True', 'TRUE', 'on', 'yes')


class AssetPermission(BasePermission):
    """Reads: roles in view.read_roles (None = any signed-in role). Writes: school_admin (a group owner acting in
    a school is a school_admin via get_role) and the platform super_admin, who manages everything. Every signature
    capture is audit-logged with the acting user and the consent flag."""
    message = 'Only administrators can change school identity.'

    def has_permission(self, request, view):
        role = get_role(request.user)
        if role is None:
            return False
        if request.method in SAFE_METHODS:
            allowed = getattr(view, 'read_roles', None)
            if allowed is not None and role not in allowed:
                self.message = 'Only administrators can view signing authorities.'
                return False
            return True
        return role in (SCHOOL_ADMIN, SUPER_ADMIN)


class _ScopedThrottleMixin:
    """Throttle scope `identity_upload` for state-changing requests only."""

    @property
    def throttle_scope(self):
        request = getattr(self, 'request', None)
        if request is not None and request.method not in SAFE_METHODS:
            return 'identity_upload'
        return None


def theme_fields(color):
    """theme_color (None = default) plus the computed, read-only foreground and contrast ratio.
    With no colour chosen, foreground/contrast describe the default brand navy."""
    effective = color or tc.DEFAULT_THEME_HEX
    return {'theme_color': color or None, 'theme_foreground': tc.best_foreground(effective),
            'theme_contrast': tc.theme_contrast(effective)}


def public_identity(request, organization):
    """{logo_url, cover_url, logo_updated_at, cover_updated_at, theme_*} for an organization (public data)."""
    from academics.models import SchoolSettings
    ss = SchoolSettings.all_objects.filter(organization=organization).first()
    br = OrganizationBranding.objects.filter(organization=organization).first()
    return {
        'logo_url': sign_file_url(request, ss.logo) if ss is not None and ss.logo else None,
        'cover_url': sign_file_url(request, br.cover) if br is not None and br.cover else None,
        'logo_updated_at': br.logo_updated_at if br is not None else None,
        'cover_updated_at': br.cover_updated_at if br is not None else None,
        **theme_fields(br.theme_color if br is not None else None),
    }


def _bad(message):
    return Response({'detail': message}, status=status.HTTP_400_BAD_REQUEST)


def _delete_old(field_name, storage):
    if field_name:
        try:
            storage.delete(field_name)
        except Exception:
            pass


class IdentityView(_ScopedThrottleMixin, APIView):
    """GET/PUT/PATCH/DELETE /tenants/identity/ - school logo and cover image."""
    permission_classes = [IsAuthenticated, IsSameTenant, AssetPermission]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    FIELDS = ('logo', 'cover')

    def get(self, request):
        from rest_framework.serializers import DateTimeField
        data = public_identity(request, request.organization)
        f = DateTimeField()
        for k in ('logo_updated_at', 'cover_updated_at'):
            data[k] = f.to_representation(data[k]) if data[k] else None
        return Response(data)

    def _save(self, request):
        data = request.data
        if not hasattr(data, 'get'):
            return _bad('Send a JSON object or multipart form.')
        files = {f: request.FILES.get(f) for f in self.FIELDS if request.FILES.get(f) is not None}
        has_theme = 'theme_color' in data
        new_theme = None
        if has_theme:
            try:
                new_theme = tc.validate_theme_color(data.get('theme_color'))
            except tc.ThemeColorError as exc:
                return _bad(str(exc))
        if not files and not has_theme:
            return _bad('Upload a "logo" and/or "cover" image file, or send "theme_color".')
        processed = {}
        try:  # validate everything first: nothing is saved unless all files pass
            if 'logo' in files:
                processed['logo'] = iu.process_logo(iu.read_upload(files['logo'], iu.MAX_UPLOAD_BYTES))
            if 'cover' in files:
                processed['cover'] = iu.process_cover(iu.read_upload(files['cover'], iu.MAX_COVER_BYTES))
        except iu.ImageRejected as exc:
            return _bad(str(exc))
        self._store(request, processed, has_theme, new_theme)
        return self.get(request)

    @transaction.atomic
    def _store(self, request, processed, has_theme=False, new_theme=None):
        from academics.models import SchoolSettings
        org = request.organization
        now = timezone.now()
        branding, _ = OrganizationBranding.objects.get_or_create(organization=org)
        branding.updated_by = request.user
        for field, img in processed.items():
            if field == 'logo':
                ss, _ = SchoolSettings.all_objects.get_or_create(organization=org)
                old = ss.logo.name if ss.logo else None
                ss.logo.save(img.random_name(), ContentFile(img.content), save=True)
                branding.logo_updated_at = now
            else:
                old = branding.cover.name if branding.cover else None
                branding.cover.save(img.random_name(), ContentFile(img.content), save=False)
                branding.cover_updated_at = now
            holder = ss.logo if field == 'logo' else branding.cover
            if old and old != holder.name:
                transaction.on_commit(lambda o=old, st=holder.storage: _delete_old(o, st))
            record_audit(request, org, f'identity_{field}_upload', branding,
                         extra={'field': field, 'bytes': len(img.content), 'width': img.width,
                                'height': img.height})
        if has_theme and (branding.theme_color or None) != new_theme:
            branding.theme_color = new_theme
            record_audit(request, org, 'identity_theme_color_update', branding, extra={'field': 'theme_color'})
        branding.save()

    def put(self, request):
        return self._save(request)

    def patch(self, request):
        return self._save(request)

    @transaction.atomic
    def delete(self, request):
        from academics.models import SchoolSettings
        field = request.query_params.get('field')
        if field not in self.FIELDS:
            return _bad('Query parameter "field" must be "logo" or "cover".')
        org = request.organization
        branding, _ = OrganizationBranding.objects.get_or_create(organization=org)
        if field == 'logo':
            ss = SchoolSettings.all_objects.filter(organization=org).first()
            holder = ss.logo if ss is not None else None
        else:
            ss = None
            holder = branding.cover
        if holder:
            old, storage = holder.name, holder.storage
            if field == 'logo':
                ss.logo = None
                ss.save(update_fields=['logo', 'updated_at'])
                branding.logo_updated_at = timezone.now()
            else:
                branding.cover = None
                branding.cover_updated_at = timezone.now()
            branding.updated_by = request.user
            branding.save()
            transaction.on_commit(lambda: _delete_old(old, storage))
            record_audit(request, org, f'identity_{field}_remove', branding, extra={'field': field})
        return self.get(request)


class _AuthorityBase(_ScopedThrottleMixin):
    permission_classes = [IsAuthenticated, IsSameTenant, AssetPermission]
    read_roles = (SCHOOL_ADMIN, SUPER_ADMIN)

    def queryset(self, request):
        return SchoolAuthority.all_objects.filter(organization=request.organization)

    def serialize(self, request, obj):
        return SchoolAuthoritySerializer(obj, context={'request': request}).data

    @staticmethod
    def _apply_defaults(authority, *, want_default, org_id):
        """Keep `default_uses` consistent: subset of uses, empty when inactive, and at most one
        authority per (organization, use) holding a use."""
        uses = list(authority.uses or [])
        if want_default is True:
            authority.default_uses = uses
        elif want_default is False:
            authority.default_uses = []
        authority.default_uses = [u for u in (authority.default_uses or []) if u in uses]
        if not authority.is_active:
            authority.default_uses = []
        if authority.default_uses:
            for other in (SchoolAuthority.all_objects.select_for_update()
                          .filter(organization_id=org_id).exclude(pk=authority.pk)):
                kept = [u for u in (other.default_uses or []) if u not in authority.default_uses]
                if kept != (other.default_uses or []):
                    other.default_uses = kept
                    other.save(update_fields=['default_uses', 'updated_at'])


class AuthorityListView(_AuthorityBase, APIView):
    """GET (plain JSON array; ?is_active=true|false) / POST /tenants/authorities/"""

    def get(self, request):
        qs = self.queryset(request)
        flag = request.query_params.get('is_active')
        if flag is not None:
            qs = qs.filter(is_active=flag.lower() in ('1', 'true', 'yes'))
        return Response([self.serialize(request, a) for a in qs.select_related('signed_by')])

    @transaction.atomic
    def post(self, request):
        ser = SchoolAuthoritySerializer(data=request.data, context={'request': request})
        ser.is_valid(raise_exception=True)
        want_default = ser.validated_data.pop('is_default', None)
        authority = SchoolAuthority(organization=request.organization, **ser.validated_data)
        self._apply_defaults(authority, want_default=want_default, org_id=request.organization.pk)
        authority.save()
        record_audit(request, request.organization, 'authority_create', authority,
                     extra={'authority_id': str(authority.pk), 'uses': authority.uses})
        return Response(self.serialize(request, authority), status=status.HTTP_201_CREATED)


class AuthorityDetailView(_AuthorityBase, APIView):
    """GET/PATCH/DELETE (deactivate) /tenants/authorities/<id>/"""

    def _get(self, request, pk):
        return self.queryset(request).select_for_update().filter(pk=pk).first() \
            if request.method not in SAFE_METHODS else self.queryset(request).filter(pk=pk).first()

    def get(self, request, pk):
        obj = self._get(request, pk)
        if obj is None:
            return Response({'detail': 'Not found.'}, status=404)
        return Response(self.serialize(request, obj))

    @transaction.atomic
    def patch(self, request, pk):
        obj = self._get(request, pk)
        if obj is None:
            return Response({'detail': 'Not found.'}, status=404)
        before = {'name': obj.name, 'designation': obj.designation, 'uses': list(obj.uses or []),
                  'is_active': obj.is_active, 'default_for': list(obj.default_uses or [])}
        ser = SchoolAuthoritySerializer(obj, data=request.data, partial=True, context={'request': request})
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        want_default = data.pop('is_default', None)
        for k, v in data.items():
            setattr(obj, k, v)
        self._apply_defaults(obj, want_default=want_default, org_id=request.organization.pk)
        obj.save()
        after = {'name': obj.name, 'designation': obj.designation, 'uses': list(obj.uses or []),
                 'is_active': obj.is_active, 'default_for': list(obj.default_uses or [])}
        record_audit(request, request.organization, 'authority_update', obj, before=before, after=after,
                     extra={'authority_id': str(obj.pk)})
        return Response(self.serialize(request, obj))

    put = patch

    @transaction.atomic
    def delete(self, request, pk):
        """Deactivate (soft delete): the signature image and history are kept."""
        obj = self._get(request, pk)
        if obj is None:
            return Response({'detail': 'Not found.'}, status=404)
        obj.is_active = False
        obj.default_uses = []
        obj.save(update_fields=['is_active', 'default_uses', 'updated_at'])
        record_audit(request, request.organization, 'authority_deactivate', obj,
                     extra={'authority_id': str(obj.pk)})
        return Response(self.serialize(request, obj))


class AuthoritySignatureView(_AuthorityBase, APIView):
    """POST /tenants/authorities/<id>/signature/  multipart `file` OR JSON {"data_url"} + consent."""
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @transaction.atomic
    def post(self, request, pk):
        obj = self.queryset(request).select_for_update().filter(pk=pk).first()
        if obj is None:
            return Response({'detail': 'Not found.'}, status=404)
        if not obj.is_active:
            return _bad('This authority is inactive. Reactivate it before adding a signature.')
        data = request.data
        if not hasattr(data, 'get'):
            return _bad('Send a JSON object or multipart form.')
        if data.get('consent') not in _TRUE:
            return _bad('Consent is required: confirm the signatory has agreed to this signature being '
                        'used on school documents ({"consent": true}).')
        upload = request.FILES.get('file') if hasattr(request, 'FILES') else None
        data_url = data.get('data_url')
        if upload is not None and data_url:
            return _bad('Send either "file" or "data_url", not both.')
        if upload is None and not data_url:
            return _bad('Send a "file" upload or a "data_url" (data:image/png;base64,...).')
        try:
            raw = iu.read_upload(upload) if upload is not None else iu.decode_data_url(data_url)
            img = iu.process_signature(raw)
        except iu.ImageRejected as exc:
            return _bad(str(exc))

        old = obj.signature.name if obj.signature else None
        storage = obj.signature.storage
        now = timezone.now()
        obj.signature.save(img.random_name(), ContentFile(img.content), save=False)
        obj.signed_by = request.user
        obj.signed_at = now
        obj.consent_confirmed_at = now
        obj.save()
        if old and old != obj.signature.name:
            transaction.on_commit(lambda: _delete_old(old, storage))
        record_audit(request, request.organization, 'authority_signature_capture', obj,
                     extra={'authority_id': str(obj.pk), 'field': 'signature',
                            'source': 'upload' if upload is not None else 'drawn',
                            'bytes': len(img.content), 'consent': True})
        return Response(self.serialize(request, obj), status=status.HTTP_200_OK)


class LocaleSettingsView(APIView):
    """GET/PATCH /tenants/locale/: the school's country, time zone, language, currency and weekend.
    Everyone signed in may read it; only school admins change it. Changes are audit-logged."""
    permission_classes = [IsAuthenticated, AssetPermission]

    def get(self, request):
        from .locale import locale_options, locale_payload
        return Response({**locale_payload(require_organization(request)), 'options': locale_options()})

    def patch(self, request):
        from .locale import LocaleSerializer, locale_payload
        organization = require_organization(request)
        before = locale_payload(organization)
        serializer = LocaleSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(organization)
        after = locale_payload(organization)
        record_audit(request, organization, 'school_locale_update', organization, before=before, after=after)
        return Response(after)
