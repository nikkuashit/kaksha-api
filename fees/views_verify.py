"""Public receipt check, opened by the QR code printed on a receipt. No login: whoever holds a receipt may check it."""
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants.branding import get_school_name

from .models import FeePayment
from .verification import code_matches, mask_name

NOT_FOUND = {'valid': False, 'detail': 'We could not verify this receipt. Check the number and the code on it.'}


class ReceiptVerifyView(APIView):
    """GET /fees/receipts/verify/<receipt number>/<code>/ -> {valid, school_name, receipt_number, amount, date, ...}.
    A wrong code and an unknown number get the same answer, so numbers cannot be probed. Only what a receipt already
    shows to its holder is returned, and the student's name is shortened."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'receipt_verify'

    def get(self, request, number, code):
        if not code_matches(number, code):
            return Response(NOT_FOUND, status=404)
        payment = (FeePayment.objects.select_related('student_fee__student', 'student_fee__fee_structure__fee_type')
                   .filter(receipt_number=number).first())
        if payment is None:
            return Response(NOT_FOUND, status=404)
        fee = payment.student_fee
        student = fee.student
        structure = fee.fee_structure if fee.fee_structure_id else None
        return Response({
            'valid': True,
            'school_name': get_school_name(student.organization),
            'receipt_number': payment.receipt_number,
            'amount': f'{payment.amount:.2f}',
            'date': payment.payment_date.isoformat(),
            'student': mask_name(student.full_name),
            'fee_type': structure.fee_type.name if structure and structure.fee_type_id else '',
            'method': payment.get_payment_method_display(),
        })
