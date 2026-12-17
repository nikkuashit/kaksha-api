"""
Fee Management URL Configuration

Routes for fee types, structures, discounts, student fees, payments, and reports.
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    FeeTypeViewSet,
    FeeStructureViewSet,
    FeeDiscountViewSet,
    StudentFeeViewSet,
    FeePaymentViewSet,
    FeeReportsViewSet,
    PaymentGatewayViewSet,
    FeeReminderViewSet,
)
from .views_verify import ReceiptVerifyView
from .views_heads import FeeHeadViewSet, ReceiptTemplateView, ReceiptTemplatePreviewView
from .webhooks import razorpay_webhook

router = DefaultRouter()
router.register(r'fee-types', FeeTypeViewSet, basename='fee-type')
router.register(r'structures', FeeStructureViewSet, basename='fee-structure')
router.register(r'discounts', FeeDiscountViewSet, basename='fee-discount')
router.register(r'student-fees', StudentFeeViewSet, basename='student-fee')
router.register(r'payments', FeePaymentViewSet, basename='fee-payment')
router.register(r'reports', FeeReportsViewSet, basename='fee-report')
router.register(r'fee-reminders', FeeReminderViewSet, basename='fee-reminder')
router.register(r'fee-heads', FeeHeadViewSet, basename='fee-head')
router.register(r'payment-gateway', PaymentGatewayViewSet, basename='payment-gateway')

urlpatterns = [
    path('receipts/verify/<str:number>/<str:code>/', ReceiptVerifyView.as_view(), name='receipt-verify'),
    path('receipt-template/preview/', ReceiptTemplatePreviewView.as_view(), name='receipt-template-preview'),
    path('receipt-template/', ReceiptTemplateView.as_view(), name='receipt-template'),
    path('', include(router.urls)),
    # Razorpay webhook endpoint (no authentication required)
    path('webhooks/razorpay/', razorpay_webhook, name='razorpay-webhook'),
]
