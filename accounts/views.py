"""
Views for Accounts App - User Management with RBAC
Simplified without multi-tenancy
"""

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
import uuid

from rest_framework.permissions import IsAuthenticated
from .permissions import IsSchoolAdmin, SUPER_ADMIN, get_group_access_for, get_role, is_super_admin
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from .models import UserProfile
from tenants.audit import record_sign_in_event
from django.http import HttpResponse
from .serializers import (
    UserSerializer, UserProfileSerializer, UserListSerializer,
    UserCreateSerializer, UserUpdateSerializer, PasswordChangeSerializer,
    SelfPasswordChangeSerializer, RoleSerializer, UserCreateResponseSerializer,
    BulkUserImportSerializer
)
from .bulk_import import generate_import_template, parse_excel_file, create_users_from_data, ExcelParseError


# Role-based (UserProfile.role), never Django's is_staff.
IsAdminOrStaff = IsSchoolAdmin  # kept as an alias for older imports


class UserViewSet(viewsets.ModelViewSet):
    """
    ViewSet for User management
    Handles CRUD operations for users with profiles
    """
    permission_classes = [IsSchoolAdmin]
    pagination_class = None

    def get_serializer_class(self):
        """
        Use different serializers for different actions
        """
        if self.action == 'create':
            return UserCreateSerializer
        elif self.action in ['update', 'partial_update']:
            return UserUpdateSerializer
        elif self.action == 'list':
            return UserListSerializer
        return UserProfileSerializer

    def _scoped_profiles(self):
        """Every profile the requester may manage: all of them for a
        super_admin, otherwise only the requester's OWN school (nothing at
        all if they have none). No list filters applied."""
        queryset = UserProfile.objects.select_related('user', 'organization')
        if is_super_admin(self.request.user):
            return queryset
        acting = get_group_access_for(self.request.user)
        if acting is not None:  # group owner acting inside a member school
            return queryset.filter(organization_id=acting.organization_id)
        profile = getattr(self.request.user, 'profile', None)
        org_id = getattr(profile, 'organization_id', None)
        if org_id is None:
            return queryset.none()
        return queryset.filter(organization_id=org_id)

    def _find_profile(self, pk):
        """Resolve `pk` as a user pk OR a profile UUID inside the scoped
        queryset; None when there is no match (never raises)."""
        queryset = self._scoped_profiles()
        try:
            return queryset.get(user__pk=int(pk))
        except (ValueError, TypeError, OverflowError, UserProfile.DoesNotExist):
            pass
        try:
            return queryset.get(pk=uuid.UUID(str(pk)))
        except (ValueError, TypeError, UserProfile.DoesNotExist):
            return None

    def get_queryset(self):
        """
        Return user profiles with filtering support, scoped to the
        requesting user's own organization. Only super_admin (platform
        staff) can see users across every organization - everyone else
        (school_admin, school_staff, etc.) must only see their own
        tenant's users, mirroring the scoping already enforced on
        academics/other tenant-scoped apps via IsSameTenant.
        By default, excludes students since they are managed via /academics/students/
        """
        queryset = self._scoped_profiles()

        # Support filtering by query parameters
        role = self.request.query_params.get('role', None)
        is_active = self.request.query_params.get('is_active', None)
        search = self.request.query_params.get('search', None)
        include_students = self.request.query_params.get('include_students', None)

        if role:
            queryset = queryset.filter(role=role)
        elif include_students is None or include_students.lower() not in ['true', '1', 'yes']:
            # By default, exclude students from the users list
            # Students are managed separately via /academics/students/
            queryset = queryset.exclude(role='student')
        if is_active is not None:
            is_active_bool = is_active.lower() in ['true', '1', 'yes']
            queryset = queryset.filter(user__is_active=is_active_bool)
        if search:
            queryset = queryset.filter(
                Q(user__username__icontains=search) |
                Q(user__email__icontains=search) |
                Q(user__first_name__icontains=search) |
                Q(user__last_name__icontains=search) |
                Q(employee_id__icontains=search) |
                Q(admission_no__icontains=search)
            )

        return queryset.order_by('-user__date_joined')

    @staticmethod
    def _target_organization(request, role=None):
        """School a new user is placed in: the creator's own school; for a
        platform super_admin the school resolved from host/header (None for
        a new super_admin, who belongs to the platform)."""
        if is_super_admin(request.user):
            if role == SUPER_ADMIN:
                return None
            return getattr(request, 'organization', None)
        if get_group_access_for(request.user) is not None:
            return getattr(request, 'organization', None)
        return getattr(getattr(request.user, 'profile', None), 'organization', None)

    def create(self, request, *args, **kwargs):
        """
        Create a new user with profile.

        If auto_generate_credentials=True, username and password are auto-generated
        and returned in the response for SMS notification.

        New users are always scoped to the creating user's own organization
        (super_admin creating a platform-level account gets organization=None)
        - a non-super_admin has no way to assign a user to a different org.
        """
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = self._target_organization(request, serializer.validated_data.get('role'))
        profile = serializer.save(organization=organization)

        # Use response serializer that includes generated credentials
        response_serializer = UserCreateResponseSerializer(profile)
        return Response(
            response_serializer.data,
            status=status.HTTP_201_CREATED
        )

    def retrieve(self, request, *args, **kwargs):
        """
        Get a single user profile by pk (user's pk, not profile's id).
        Looked up against get_queryset() (not UserProfile.objects directly)
        so this stays scoped to the requester's own organization - otherwise
        an org_admin could fetch another org's user by guessing/incrementing
        an id even though the list view hides them.
        """
        profile = self._find_profile(kwargs.get('pk'))
        if profile is None:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        serializer = UserProfileSerializer(profile)
        return Response(serializer.data)

    def update(self, request, *args, **kwargs):
        """
        Update user and profile
        """
        partial = kwargs.pop('partial', False)
        instance = self._find_profile(kwargs.get('pk'))
        if instance is None:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        profile = serializer.save()

        return Response(UserProfileSerializer(profile).data)

    def destroy(self, request, *args, **kwargs):
        """
        Soft delete user by deactivating
        """
        instance = self._find_profile(kwargs.get('pk'))
        if instance is None:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        # Soft delete - deactivate instead of deleting
        instance.user.is_active = False
        instance.user.save()

        return Response(
            {'message': 'User deactivated successfully'},
            status=status.HTTP_204_NO_CONTENT
        )

    @action(detail=True, methods=['post'], url_path='set_password')
    def set_password(self, request, pk=None):
        """
        Set password for a user (admin only). Resetting someone else's password
        also forces them to change it at next login.
        """
        profile = self._find_profile(pk)
        if profile is None:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        serializer = PasswordChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(user=profile.user)
        # An admin-chosen password is a temporary one: the user must replace it
        # at next login (tenants/middleware.py password_change_required).
        if profile.user_id != request.user.id:
            profile.must_change_password = True
            profile.save(update_fields=['must_change_password', 'updated_at'])

        return Response(
            {'message': 'Password changed successfully', 'must_change_password': profile.must_change_password},
            status=status.HTTP_200_OK
        )

    @action(detail=False, methods=['get', 'patch'], permission_classes=[IsAuthenticated])
    def me(self, request):
        """
        Get (GET) or update (PATCH) the current user's own profile.
        PATCH only accepts first_name, last_name, phone, address, bio and an avatar image upload.
        """
        if request.method == 'PATCH':
            user = request.user
            errors = {}
            for f in ('first_name', 'last_name'):
                if f in request.data and not str(request.data.get(f) or '').strip():
                    errors[f] = ['This field may not be blank.']
            if errors:
                return Response(errors, status=status.HTTP_400_BAD_REQUEST)
            for f in ('first_name', 'last_name'):
                if f in request.data:
                    setattr(user, f, str(request.data[f]).strip()[:150])
            user.save(update_fields=['first_name', 'last_name'])
            profile = getattr(user, 'profile', None)
            if profile is None and user.is_superuser:
                # A platform owner made with `createsuperuser` has no profile row, so there was nowhere to keep a
                # phone number (the hub's "send me a test" and call tasks need one). Create it on first save.
                profile = UserProfile(user=user, role='super_admin', organization=None)
                profile._skip_student_signal = True
                profile._skip_parent_signal = True
                profile.save()
            if profile is not None:
                changed = []
                for f in ('phone', 'address', 'bio'):
                    if f in request.data:
                        setattr(profile, f, request.data.get(f) or '')
                        changed.append(f)
                avatar = request.FILES.get('avatar')
                if avatar is not None:
                    profile.avatar = avatar
                    changed.append('avatar')
                if changed:
                    try:
                        profile.full_clean(exclude=[x.name for x in profile._meta.fields if x.name not in changed])
                    except DjangoValidationError as e:
                        return Response(e.message_dict, status=status.HTTP_400_BAD_REQUEST)
                    profile.save(update_fields=changed + ['updated_at'])
        try:
            profile = request.user.profile
            serializer = UserProfileSerializer(profile, context={'request': request})
            return Response(serializer.data)
        except UserProfile.DoesNotExist:
            # Return basic user info if no profile
            return Response({
                'pk': request.user.pk,
                'username': request.user.username,
                'email': request.user.email,
                'first_name': request.user.first_name,
                'last_name': request.user.last_name,
                'is_active': request.user.is_active,
                'is_staff': request.user.is_staff,
                'is_superuser': request.user.is_superuser,
                'role': 'super_admin' if request.user.is_superuser else (
                    'platform_staff' if getattr(request.user, 'platform_member', None) else None),
                'phone': '', 'address': '', 'bio': '',
            })

    @action(detail=True, methods=['get'], permission_classes=[IsAuthenticated], url_path='login-history')
    def login_history(self, request, pk=None):
        """Last 50 sign-in events (incl. failures, with IPs) of one user. School admins
        (own school) and super admins may read anyone's; a user may read their own."""
        from tenants.audit_views import AuditLogSerializer, SIGN_IN_ACTIONS
        from tenants.models import AuditLog
        own = getattr(request.user, 'profile', None)
        target = None
        if own is not None and str(pk) in (str(request.user.pk), str(own.pk)):
            target = own
        elif get_role(request.user) in ('school_admin', 'super_admin'):
            target = self._find_profile(pk)
        if target is None:
            if get_role(request.user) in ('school_admin', 'super_admin'):
                return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
            return Response({'detail': 'You do not have permission to do this.'}, status=status.HTTP_403_FORBIDDEN)
        username = target.user.username
        rows = AuditLog.objects.filter(action__in=SIGN_IN_ACTIONS).filter(
            Q(user=target) | Q(model_name='accounts.UserProfile', object_id=str(target.pk))
            | Q(object_repr__iexact=username, model_name='accounts.UserProfile', user__isnull=True)
        ).select_related('user__user').order_by('-created_at')[:50]
        return Response(AuditLogSerializer(rows, many=True).data)

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated], url_path='change-password')
    def change_password(self, request):
        """
        Allow authenticated user to change their own password.
        If must_change_password is True, current_password is not required.
        Optionally allows changing username as well.
        """
        serializer = SelfPasswordChangeSerializer(
            data=request.data,
            context={'user': request.user}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        record_sign_in_event(request, 'password_change', user=request.user)

        return Response({
            'message': 'Password changed successfully',
            'username': request.user.username,
            'must_change_password': False
        })

    @action(detail=False, methods=['post'], url_path='bulk-import')
    def bulk_import(self, request):
        """
        Bulk import users from an Excel file.

        Accepts an Excel file with user data and creates all valid users.
        Uses database transaction - if any row fails, all are rolled back.

        Request body (multipart/form-data):
        - file: Excel file (.xlsx)
        - role: User role (school_staff, parent, student)
        - send_sms: Boolean, whether to send SMS notifications (default: false)
        """
        serializer = BulkUserImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        file = serializer.validated_data['file']
        role = serializer.validated_data['role']
        send_sms = serializer.validated_data.get('send_sms', False)

        # Parse Excel file
        try:
            valid_rows, parse_errors = parse_excel_file(file, role)
        except ExcelParseError as e:
            return Response({'success': False, 'message': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        if parse_errors:
            return Response({
                'success': False,
                'message': 'Validation errors found in Excel file',
                'total_rows': len(valid_rows) + len(parse_errors),
                'valid_rows': len(valid_rows),
                'error_count': len(parse_errors),
                'errors': parse_errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        if not valid_rows:
            return Response({
                'success': False,
                'message': 'No valid data rows found in Excel file',
                'total_rows': 0,
            }, status=status.HTTP_400_BAD_REQUEST)

        # Create users
        organization = self._target_organization(request)
        created_users, create_errors = create_users_from_data(valid_rows, role, send_sms, organization=organization)

        if create_errors:
            return Response({
                'success': False,
                'message': 'Import failed - all changes rolled back',
                'total_rows': len(valid_rows),
                'error_count': len(create_errors),
                'errors': create_errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'success': True,
            'message': f'Successfully imported {len(created_users)} users',
            'total_rows': len(valid_rows),
            'success_count': len(created_users),
            'created_users': created_users,
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='import-template')
    def import_template(self, request):
        """
        Download Excel template for bulk user import.

        Query parameters:
        - role: User role (school_staff, parent, student)

        Returns an Excel file with proper headers and sample data.
        """
        role = request.query_params.get('role', 'school_staff')

        if role not in ['school_staff', 'parent', 'student']:
            return Response({
                'error': f"Invalid role: {role}. Must be one of: school_staff, parent, student"
            }, status=status.HTTP_400_BAD_REQUEST)

        # Generate template
        excel_content = generate_import_template(role)

        # Create response with Excel file
        response = HttpResponse(
            excel_content,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{role}_import_template.xlsx"'

        return response


class RoleViewSet(viewsets.ViewSet):
    """
    ViewSet for listing available roles
    """
    permission_classes = [IsAuthenticated]

    def list(self, request):
        """
        Return list of available roles
        """
        roles = [
            {
                'id': 'school_admin',
                'name': 'school_admin',
                'display_name': 'School Administrator',
                'description': 'Full access to school management'
            },
            {
                'id': 'school_staff',
                'name': 'school_staff',
                'display_name': 'School Staff / Teacher',
                'description': 'Access to class management, attendance, and grades'
            },
            {
                'id': 'counsellor',
                'name': 'counsellor',
                'display_name': 'Counsellor',
                'description': 'Behaviour and counselling log; read access to students'
            },
            {
                'id': 'clerk',
                'name': 'clerk',
                'display_name': 'Office Clerk',
                'description': 'Admissions, student records and certificates'
            },
            {
                'id': 'accountant',
                'name': 'accountant',
                'display_name': 'Accountant',
                'description': 'Fees and payments'
            },
            {
                'id': 'nurse',
                'name': 'nurse',
                'display_name': 'School Nurse',
                'description': 'Student health records, immunisations and sick-bay visits'
            },
            {
                'id': 'parent',
                'name': 'parent',
                'display_name': 'Parent / Guardian',
                'description': 'View children\'s information'
            },
            {
                'id': 'student',
                'name': 'student',
                'display_name': 'Student',
                'description': 'View own information'
            },
        ]
        if is_super_admin(request.user):
            # Only a platform administrator may mint chain owners/viewers (via /tenants/groups/<id>/members/).
            roles.append({
                'id': 'group_admin',
                'name': 'group_admin',
                'display_name': 'School Group Administrator',
                'description': 'Owner or viewer of a chain of schools (no school of their own)'
            })
        return Response(roles)
