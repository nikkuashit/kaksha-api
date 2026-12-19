"""
URL configuration for kaksha project.
"""

from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from .private_files import serve_private_file, serve_public_media
from accounts.permissions import IsSuperAdminOrDebug
from . import auth_views
from .views import health
from .search import GlobalSearchView
from drf_yasg.views import get_schema_view
from drf_yasg import openapi

# Swagger/OpenAPI Schema
schema_view = get_schema_view(
    openapi.Info(
        title="Kaksha API",
        default_version="v1",
        description="""
        # Kaksha - School Management System API

        A comprehensive REST API for managing multi-school data including:
        - School configuration and settings
        - Navigation menu management
        - Content sections (About, News, Events, Gallery, etc.)
        - Media file uploads
        - User authentication with JWT tokens

        ## Authentication
        Use JWT Bearer token in the Authorization header:
        ```
        Authorization: Bearer <your_token_here>
        ```

        ## Get Started
        1. Schools sign up at `/tenants/signup/` (there is no public user registration)
        2. Login to get your JWT tokens at `/auth/login/`
        3. Use the access token for authenticated requests
        """,
        terms_of_service="https://kaksha.curiositydesk.com/terms",
        # PLACEHOLDER: replace with the real support address before launch.
        contact=openapi.Contact(email="support@kaksha.curiositydesk.com"),
        license=openapi.License(name="MIT License"),
    ),
    public=True,
    # Public only while DEBUG; super_admin only otherwise.
    permission_classes=(IsSuperAdminOrDebug,),
)

urlpatterns = [
    path("health/", health, name="health"),
    # Global people search (students / parents / staff), scoped by school and role
    path("search/", GlobalSearchView.as_view(), name="global-search"),
    # Private uploads: signed, short-lived, school-scoped links (kaksha/private_files.py)
    path("files/<str:token>/<path:name>", serve_private_file, name="private-file"),
    path("files/<str:token>/", serve_private_file, name="private-file-noname"),
    # /media/ serves ONLY PUBLIC_MEDIA_PATH_PREFIXES (logos/banners); never the rest.
    re_path(r"^media/(?P<path>.+)$", serve_public_media, name="public-media"),
    # Admin panel
    path("admin/", admin.site.urls),
    # API Documentation - Swagger UI
    re_path(
        r"^swagger\.(?P<format>json|yaml)$",
        schema_view.without_ui(cache_timeout=0),
        name="schema-json",
    ),
    path(
        "swagger/",
        schema_view.with_ui("swagger", cache_timeout=0),
        name="schema-swagger-ui",
    ),
    # API Documentation - ReDoc
    path("redoc/", schema_view.with_ui("redoc", cache_timeout=0), name="schema-redoc"),
    # Authentication endpoints
    # Throttled / lock-out aware overrides come first (see kaksha/auth_views.py).
    # No public /auth/registration/: schools sign up via /tenants/signup/.
    path("auth/login/", auth_views.LoginView.as_view(), name="rest_login"),
    path("auth/password/reset/", auth_views.PasswordResetView.as_view(), name="rest_password_reset"),
    path(
        "auth/password/reset/confirm/",
        auth_views.PasswordResetConfirmView.as_view(),
        name="rest_password_reset_confirm",
    ),
    path("auth/password/change/", auth_views.PasswordChangeView.as_view(), name="rest_password_change"),
    path("auth/logout/", auth_views.LogoutView.as_view(), name="rest_logout"),
    path("auth/", include("dj_rest_auth.urls")),
    # Accounts API endpoints (User Management)
    path("accounts/", include("accounts.urls")),
    # Tenants API endpoints (platform-level Organization/School management)
    path("tenants/", include("tenants.urls")),
    # Communications API endpoints (Circulars, PTM booking, SMS/email logs, announcements)
    path("communications/", include("communications.urls")),
    # Workflows API endpoints (Requests, Approvals, Clearances)
    path("workflows/", include("workflows.urls")),
    # Notifications API endpoints
    path("notifications/", include("notifications.urls")),
    path("platform/", include("platform_ops.urls")),
    path("support/", include("platform_ops.urls_support")),
    # Academics API endpoints (Students, Classes, Academic Years)
    path("academics/", include("academics.urls")),
    # Org onboarding data import (templates, validate, chunked commit)
    path("onboarding/", include("onboarding.urls")),
    # HR API endpoints (Departments, Employees, Leave Management)
    path("hr/", include("hr.urls")),
    # Transport API endpoints (Vehicles, Drivers, Routes, Bus Stops)
    path("transport/", include("transport.urls")),
    # Fees API endpoints (Fee categories, structures, payments, reports)
    path("fees/", include("fees.urls")),
    path("welfare/", include("welfare.urls")),
    path("houses/", include("houses.urls")),
    path("student-leave/", include("student_leave.urls")),
    # Student Certificates API endpoints (Digital certificates with QR verification)
    path("certificates/", include("student_certificates.urls")),
    # Timetable API endpoints (Periods, Schedules, Substitutions)
    path("timetable/", include("timetable.urls")),
    # Reports API endpoints (Report templates, generation, analytics, dashboards)
    path("reports/", include("reports.urls")),
    # Library API endpoints (Books, Issues, Reservations, Fine Management)
    path("library/", include("library.urls")),
    # Visitors API endpoints (Visitor management, check-in/out, passes, reports)
    path("visitors/", include("visitors.urls")),
    # Inventory API endpoints (Assets, Categories, Locations, Maintenance, Transfers)
    path("inventory/", include("inventory.urls")),
    # ID Cards API endpoints (Student ID card PDF generation)
    path("id-cards/", include("id_cards.urls")),
    # India compliance: UDISE+-style export, TC/CC registers, co-scholastic grades
    path("compliance/", include("compliance.urls")),
    # Student health records (FR147-FR150). NB: /health/ exactly is the uptime probe.
    path("health/", include("health.urls")),
    # Behaviour & counselling log
    path("conduct/", include("conduct.urls")),
    path("report-tools/", include("report_tools.urls")),
    # School groups (chains): owner dashboards, billing roll-up, reports, add-a-school
    path("groups/", include("tenants.urls_groups")),
]

urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

# Serve static and media files
# In production, whitenoise middleware handles static files
# But we keep this for development and as fallback
# urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
# urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Customize admin site
admin.site.site_header = "Kaksha Admin"
admin.site.site_title = "Kaksha Admin Portal"
admin.site.index_title = "Welcome to Kaksha"
