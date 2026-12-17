from django.urls import path

from . import views, views_templates

urlpatterns = [
    path('settings/', views.SettingsView.as_view(), name='hub-settings'),
    path('policies/', views.PoliciesView.as_view(), name='hub-policies'),
    path('policies/<str:event_type>/', views.PolicyDetailView.as_view(), name='hub-policy'),
    path('usage/', views.UsageView.as_view(), name='hub-usage'),
    path('events/', views.EventsView.as_view(), name='hub-events'),
    path('deliveries/<uuid:pk>/acknowledge/', views.AcknowledgeView.as_view(), name='hub-acknowledge'),
    path('ack/<str:token>/', views.PublicAckView.as_view(), name='hub-public-ack'),
    path('call-tasks/', views.CallTasksView.as_view(), name='hub-call-tasks'),
    path('call-tasks/<uuid:pk>/claim/', views.ClaimView.as_view(), name='hub-call-task-claim'),
    path('call-tasks/<uuid:pk>/complete/', views.CompleteView.as_view(), name='hub-call-task-complete'),
    path('call-tasks/<uuid:pk>/reveal/', views.RevealView.as_view(), name='hub-call-task-reveal'),
    path('call-tasks/<uuid:pk>/reassign/', views.ReassignView.as_view(), name='hub-call-task-reassign'),
    path('me/preferences/', views.MyPreferencesView.as_view(), name='hub-my-preferences'),
    path('test-send/', views.TestSendView.as_view(), name='hub-test-send'),
    path('health/', views.HealthView.as_view(), name='hub-health'),
    path('deliveries/', views.DeliveriesView.as_view(), name='hub-deliveries'),
    path('templates/', views_templates.TemplateListView.as_view(), name='hub-templates'),
    path('templates/sync/', views_templates.TemplateSyncView.as_view(), name='hub-templates-sync'),
    path('templates/<uuid:pk>/', views_templates.TemplateDetailView.as_view(), name='hub-template'),
    path('webhooks/<str:provider>/', views.WebhookView.as_view(), name='hub-webhook'),
]
