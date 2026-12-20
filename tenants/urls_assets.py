from django.urls import path

from .views_assets import AuthorityDetailView, AuthorityListView, AuthoritySignatureView, IdentityView, LocaleSettingsView

urlpatterns = [
    path('identity/', IdentityView.as_view(), name='identity'),
    path('locale/', LocaleSettingsView.as_view(), name='locale'),
    path('authorities/', AuthorityListView.as_view(), name='authority-list'),
    path('authorities/<uuid:pk>/', AuthorityDetailView.as_view(), name='authority-detail'),
    path('authorities/<uuid:pk>/signature/', AuthoritySignatureView.as_view(), name='authority-signature'),
]
