from django.urls import path

from . import views, views_nurse

urlpatterns = [
    path('students/<uuid:student_id>/record/', views.HealthRecordView.as_view(), name='health-record'),
    path('students/<uuid:student_id>/vaccinations/', views.VaccinationView.as_view(), name='health-vaccinations'),
    path('students/<uuid:student_id>/sickbay/', views.SickBayView.as_view(), name='health-sickbay'),
    path('students/<uuid:student_id>/verify/', views.VerifyView.as_view(), name='health-verify'),
    path('classes/<uuid:section_id>/emergency-list/', views.EmergencyListView.as_view(), name='health-emergency-list'),
    path('trip/<uuid:trip_id>/emergency-summary/', views.TripEmergencySummaryView.as_view(), name='health-trip-emergency'),
    path('students/', views_nurse.StudentLookupView.as_view(), name='health-student-lookup'),
    path('students/<uuid:student_id>/screenings/', views_nurse.ScreeningView.as_view(), name='health-screenings'),
    path('students/<uuid:student_id>/vaccinations/<uuid:vaccination_id>/',
         views_nurse.VaccinationItemView.as_view(), name='health-vaccination-item'),
    path('students/<uuid:student_id>/sickbay/<uuid:visit_id>/',
         views_nurse.SickBayItemView.as_view(), name='health-sickbay-item'),
    path('nurse/dashboard/', views_nurse.NurseDashboardView.as_view(), name='health-nurse-dashboard'),
    path('overview/', views.OverviewView.as_view(), name='health-overview'),
    path('my-children/<uuid:student_id>/record/', views.HealthRecordView.as_view(parent_only=True),
         name='health-my-child-record'),
]
