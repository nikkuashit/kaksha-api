from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register(r'entries', views.BehaviourEntryViewSet, basename='conduct-entry')

urlpatterns = [
    path('summary/', views.FollowUpSummaryView.as_view(), name='conduct-summary'),
    path('my-children/<uuid:student_id>/', views.ParentBehaviourView.as_view(), name='conduct-my-child'),
    path('', include(router.urls)),
]
