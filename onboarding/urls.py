from django.urls import path

from . import views

runs = views.OnboardingRunViewSet

urlpatterns = [
    path('datasets/', views.dataset_list, name='onboarding-datasets'),
    path('datasets/<slug:key>/template/', views.dataset_template, name='onboarding-dataset-template'),
    path('template/', views.workbook_template, name='onboarding-template'),
    path('runs/', runs.as_view({'get': 'list', 'post': 'create'}), name='onboarding-runs'),
    path('runs/<uuid:pk>/', runs.as_view({'get': 'retrieve', 'delete': 'destroy'}), name='onboarding-run'),
    path('runs/<uuid:pk>/commit/', runs.as_view({'post': 'commit'}), name='onboarding-run-commit'),
    path('runs/<uuid:pk>/errors/', runs.as_view({'get': 'errors'}), name='onboarding-run-errors'),
]
