from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    CertificateRegisterViewSet, CoScholasticViewSet, RegisterVerifyView, StudentProfileViewSet, UdiseViewSet,
)

router = DefaultRouter()
router.register(r'udise', UdiseViewSet, basename='udise')
router.register(r'certificates', CertificateRegisterViewSet, basename='cert-register')
router.register(r'co-scholastic', CoScholasticViewSet, basename='co-scholastic')
router.register(r'student-profiles', StudentProfileViewSet, basename='student-profile')

urlpatterns = [
    path('verify/', RegisterVerifyView.as_view(), name='cert-register-verify'),
] + router.urls
