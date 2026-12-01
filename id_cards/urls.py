"""
ID Cards App URLs
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import StudentIDCardView, BulkIDCardView, IDCardViewSet

router = DefaultRouter()
router.register(r'cards', IDCardViewSet, basename='id-card')

urlpatterns = [
    path('students/<uuid:student_id>/generate/', StudentIDCardView.as_view(), name='id-card-generate'),
    path('generate-bulk/', BulkIDCardView.as_view(), name='id-card-generate-bulk'),
    path('', include(router.urls)),
]
