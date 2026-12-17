from django.urls import path

from . import views

urlpatterns = [
    path('me/', views.MeView.as_view(), name='platform-me'),
    path('settings/', views.SettingsView.as_view(), name='platform-settings'),
    path('team/', views.TeamView.as_view(), name='platform-team'),
    path('team/<uuid:pk>/', views.TeamDetailView.as_view(), name='platform-team-member'),
    path('team/<uuid:pk>/reset-password/', views.TeamResetPasswordView.as_view(), name='platform-team-reset'),
]
