"""
Certificate URLs

URL configuration for the student_certificates app.
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    CertificateTemplateViewSet,
    CertificateRequestViewSet,
    CertificateViewSet,
    CertificateVerifyView,
)

router = DefaultRouter()
router.register(r'templates', CertificateTemplateViewSet, basename='certificate-templates')
router.register(r'requests', CertificateRequestViewSet, basename='certificate-requests')
router.register(r'certificates', CertificateViewSet, basename='certificates')

urlpatterns = [
    # Router URLs
    path('', include(router.urls)),

    # Public verification endpoints
    path('verify/', CertificateVerifyView.as_view(), name='certificate-verify-post'),
    path('verify/<str:verification_code>/', CertificateVerifyView.as_view(), name='certificate-verify'),
]
