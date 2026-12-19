from django.urls import path

from . import views_help, views_lookin, views_support

urlpatterns = [
    path('look-in/', views_lookin.SchoolStatusView.as_view(), name='support-lookin'),
    path('tickets/', views_support.TicketsView.as_view(), name='support-tickets'),
    path('tickets/<int:pk>/', views_support.TicketDetailView.as_view(), name='support-ticket'),
    path('tickets/<int:pk>/reply/', views_support.TicketReplyView.as_view(), name='support-ticket-reply'),
    path('help/', views_help.SchoolHelpView.as_view(), name='support-help'),
    path('help/<slug:slug>/', views_help.SchoolHelpArticleView.as_view(), name='support-help-article'),
]
