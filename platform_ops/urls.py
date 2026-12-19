from django.urls import path

from . import views, views_2fa, views_lookin, views_overview, views_schools, views_tickets

urlpatterns = [
    path('me/', views.MeView.as_view(), name='platform-me'),
    path('2fa/', views_2fa.StatusView.as_view(), name='platform-2fa'),
    path('2fa/setup/', views_2fa.SetupView.as_view(), name='platform-2fa-setup'),
    path('2fa/enable/', views_2fa.EnableView.as_view(), name='platform-2fa-enable'),
    path('2fa/verify/', views_2fa.VerifyView.as_view(), name='platform-2fa-verify'),
    path('overview/', views_overview.OverviewView.as_view(), name='platform-overview'),
    path('search/', views_overview.SearchView.as_view(), name='platform-search'),
    path('schools/', views_schools.SchoolListView.as_view(), name='platform-schools'),
    path('schools/<uuid:pk>/', views_schools.SchoolDetailView.as_view(), name='platform-school'),
    path('schools/<uuid:pk>/features/', views_schools.SchoolFeaturesView.as_view(), name='platform-school-features'),
    path('schools/<uuid:pk>/reset-admin-password/', views_schools.SchoolAdminPasswordView.as_view(),
         name='platform-school-reset-admin'),
    path('tickets/', views_tickets.TicketListView.as_view(), name='platform-tickets'),
    path('tickets/assignees/', views_tickets.TeamForAssignView.as_view(), name='platform-ticket-assignees'),
    path('tickets/<int:pk>/', views_tickets.TicketDetailView.as_view(), name='platform-ticket'),
    path('tickets/<int:pk>/messages/', views_tickets.TicketMessageView.as_view(), name='platform-ticket-message'),
    path('schools/<uuid:pk>/look-in/', views_lookin.StartView.as_view(), name='platform-lookin-start'),
    path('look-in/', views_lookin.CurrentView.as_view(), name='platform-lookin'),
    path('look-in/end/', views_lookin.EndView.as_view(), name='platform-lookin-end'),
    path('audit/', views.AuditView.as_view(), name='platform-audit'),
    path('settings/', views.SettingsView.as_view(), name='platform-settings'),
    path('team/', views.TeamView.as_view(), name='platform-team'),
    path('team/<uuid:pk>/', views.TeamDetailView.as_view(), name='platform-team-member'),
    path('team/<uuid:pk>/reset-2fa/', views.TeamResetTwoFactorView.as_view(), name='platform-team-reset-2fa'),
    path('team/<uuid:pk>/reset-password/', views.TeamResetPasswordView.as_view(), name='platform-team-reset'),
]
