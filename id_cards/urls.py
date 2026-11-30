"""
ID Cards App URLs
"""
from django.urls import path
from .views import StudentIDCardView, BulkIDCardView

urlpatterns = [
    path('students/<uuid:student_id>/generate/', StudentIDCardView.as_view(), name='id-card-generate'),
    path('generate-bulk/', BulkIDCardView.as_view(), name='id-card-generate-bulk'),
]
