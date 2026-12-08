from django.urls import path

from .views_groups import (
    GroupBillingView, GroupDashboardView, GroupReportView, GroupSchoolCreateView, MyGroupsView,
)

urlpatterns = [
    path('mine/', MyGroupsView.as_view(), name='groups-mine'),
    path('<uuid:group_id>/dashboard/', GroupDashboardView.as_view(), name='groups-dashboard'),
    path('<uuid:group_id>/billing/', GroupBillingView.as_view(), name='groups-billing'),
    path('<uuid:group_id>/reports/<str:kind>/', GroupReportView.as_view(), name='groups-report'),
    path('<uuid:group_id>/schools/', GroupSchoolCreateView.as_view(), name='groups-school-create'),
]
