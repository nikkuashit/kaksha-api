import logging

from kaksha.errors import client_message
from tenants.mixins import (
    FeatureGatedViewSetMixin,
    TenantScopedViewSetMixin,
    scope_by_organization,
    require_organization,
)
from accounts.permissions import is_staff_or_admin
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q, Sum, Count
from datetime import date, timedelta
from decimal import Decimal

logger = logging.getLogger(__name__)

from .models import BookCategory, Book, BookCopy, BookIssue, BookReservation
from .serializers import (
    BookCategorySerializer,
    BookSerializer,
    BookListSerializer,
    BookCopySerializer,
    BookIssueSerializer,
    IssueBookSerializer,
    ReturnBookSerializer,
    BookReservationSerializer,
    LibraryStatsSerializer,
)
from .permissions import IsAdminOrStaffOrReadOnly, IsLibrarianOrAdmin, CanViewOwnLibraryRecords


def get_school(organization):
    """The School of an organization (1:1), or a 400 if none is configured yet."""
    school = getattr(organization, 'school', None)
    if school is None:
        raise ValidationError({'detail': 'This organization has no school profile yet.'})
    return school


def borrower_in_school(user, organization):
    """A borrower / reserving user must belong to the same school."""
    profile = getattr(user, "profile", None)
    return profile is not None and profile.organization_id == organization.id


class LibraryTenantMixin(TenantScopedViewSetMixin, FeatureGatedViewSetMixin):
    """
    School isolation for the library. The school ALWAYS comes from the
    request (host / X-Org-Slug / the user's own school), never from
    `?school=` / `?organization=` query parameters or the request body.
    """

    def perform_create(self, serializer):
        organization = require_organization(self.request)
        serializer.save(organization=organization, school=get_school(organization))


class BookCategoryViewSet(LibraryTenantMixin, viewsets.ModelViewSet):
    required_feature = 'library'
    """ViewSet for managing book categories"""

    queryset = BookCategory.objects.all()
    serializer_class = BookCategorySerializer
    permission_classes = [IsAdminOrStaffOrReadOnly]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "description"]
    ordering_fields = ["name", "created_at"]
    ordering = ["name"]

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == "true")

        return queryset


class BookViewSet(LibraryTenantMixin, viewsets.ModelViewSet):
    required_feature = 'library'
    """ViewSet for managing books"""

    queryset = Book.objects.all()
    permission_classes = [IsAdminOrStaffOrReadOnly]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["title", "author", "isbn", "publisher"]
    ordering_fields = ["title", "author", "publication_year", "created_at"]
    ordering = ["title"]

    def get_serializer_class(self):
        if self.action == "list":
            return BookListSerializer
        return BookSerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by category
        category_id = self.request.query_params.get("category")
        if category_id:
            queryset = queryset.filter(category_id=category_id)

        # Filter by availability
        available_only = self.request.query_params.get("available_only")
        if available_only and available_only.lower() == "true":
            queryset = queryset.filter(available_copies__gt=0)

        # Filter by active status
        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == "true")

        return queryset

    @action(detail=True, methods=["get"])
    def available_copies(self, request, pk=None):
        """Get all available copies of a book"""
        book = self.get_object()
        copies = book.book_copies.filter(status="available", is_active=True)
        serializer = BookCopySerializer(copies, many=True)
        return Response(serializer.data)


class BookCopyViewSet(LibraryTenantMixin, viewsets.ModelViewSet):
    required_feature = 'library'
    """ViewSet for managing individual book copies"""

    queryset = BookCopy.objects.all()
    serializer_class = BookCopySerializer
    permission_classes = [IsAdminOrStaffOrReadOnly]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["accession_number", "book__title", "book__author"]
    ordering_fields = ["accession_number", "created_at"]
    ordering = ["accession_number"]

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by book
        book_id = self.request.query_params.get("book")
        if book_id:
            queryset = queryset.filter(book_id=book_id)

        # Filter by status
        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param)

        # Filter by active status
        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == "true")

        return queryset


class BookIssueViewSet(LibraryTenantMixin, viewsets.ModelViewSet):
    required_feature = 'library'
    """ViewSet for managing book issues and returns"""

    queryset = BookIssue.objects.all()
    serializer_class = BookIssueSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["book_copy__book__title", "borrower__username", "borrower__email"]
    ordering_fields = ["issued_date", "due_date", "returned_date"]
    ordering = ["-issued_date"]

    def get_permissions(self):
        if self.action in ["list", "retrieve", "my_issues"]:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsLibrarianOrAdmin]
        return super().get_permissions()

    def perform_create(self, serializer):
        """Generic POST /issues/: same rules as issue_book (no double issue)."""
        organization = require_organization(self.request)
        school = get_school(organization)
        copy = serializer.validated_data["book_copy"]
        borrower = serializer.validated_data["borrower"]
        if copy.organization_id != organization.id or not borrower_in_school(borrower, organization):
            raise ValidationError({"detail": "Book copy or borrower not found in this school."})
        with transaction.atomic():
            copy = BookCopy.objects.select_for_update().get(pk=copy.pk)
            if copy.status != "available":
                raise ValidationError({"book_copy": f"This book copy is currently {copy.status}"})
            serializer.save(
                organization=organization,
                school=school,
                issued_by=self.request.user,
                returned_date=None,
                returned_to=None,
                fine_amount=Decimal("0.00"),
                fine_paid=False,
                fine_paid_date=None,
            )
            copy.status = "issued"
            copy.save()
            copy.book.update_available_copies()

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user

        # Non-staff users can only see their own issues
        if not is_staff_or_admin(user):
            queryset = queryset.filter(borrower=user)
            return queryset

        # Filter by borrower
        borrower_id = self.request.query_params.get("borrower")
        if borrower_id:
            queryset = queryset.filter(borrower_id=borrower_id)

        # Filter by status (active/returned)
        issue_status = self.request.query_params.get("issue_status")
        if issue_status == "active":
            queryset = queryset.filter(returned_date__isnull=True)
        elif issue_status == "returned":
            queryset = queryset.filter(returned_date__isnull=False)

        # Filter overdue
        overdue = self.request.query_params.get("overdue")
        if overdue and overdue.lower() == "true":
            queryset = queryset.filter(returned_date__isnull=True, due_date__lt=date.today())

        return queryset

    @action(detail=False, methods=["post"], permission_classes=[IsLibrarianOrAdmin])
    @transaction.atomic
    def issue_book(self, request):
        """Issue a book to a borrower"""
        serializer = IssueBookSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            # Get book copy (of THIS school only: another school's copy is a 404)
            book_copy = scope_by_organization(BookCopy.objects.all(), request).select_for_update().get(
                id=serializer.validated_data["book_copy_id"]
            )

            # Check if copy is available
            if book_copy.status != "available":
                return Response(
                    {"error": f"Book copy is currently {book_copy.status}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Get borrower
            from django.contrib.auth import get_user_model

            User = get_user_model()
            borrower = User.objects.get(id=serializer.validated_data["borrower_id"])
            if not borrower_in_school(borrower, book_copy.organization):
                raise User.DoesNotExist

            # Create issue record
            issue = BookIssue.objects.create(
                organization=book_copy.organization,
                school=book_copy.school,
                book_copy=book_copy,
                borrower=borrower,
                issued_by=request.user,
                due_date=serializer.validated_data["due_date"],
                notes=serializer.validated_data.get("notes", ""),
            )

            # Update book copy status
            book_copy.status = "issued"
            book_copy.save()

            # Update book available copies
            book_copy.book.update_available_copies()

            # Serialize and return
            return_serializer = BookIssueSerializer(issue)
            return Response(return_serializer.data, status=status.HTTP_201_CREATED)

        except BookCopy.DoesNotExist:
            return Response(
                {"error": "Book copy not found"}, status=status.HTTP_404_NOT_FOUND
            )
        except User.DoesNotExist:
            return Response({"error": "Borrower not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": client_message(e, logger)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"], permission_classes=[IsLibrarianOrAdmin])
    def return_book(self, request, pk=None):
        """Return a book"""
        issue = self.get_object()

        # Check if already returned
        if issue.returned_date:
            return Response(
                {"error": "This book has already been returned"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = ReturnBookSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Update issue record
        issue.returned_date = serializer.validated_data["returned_date"]
        issue.returned_to = request.user
        issue.fine_paid = serializer.validated_data.get("fine_paid", False)

        if issue.fine_paid:
            issue.fine_paid_date = date.today()

        if "notes" in serializer.validated_data:
            issue.notes = serializer.validated_data["notes"]

        # Calculate fine
        issue.calculate_fine()
        issue.save()

        # Update book copy status
        issue.book_copy.status = "available"
        issue.book_copy.save()

        # Update book available copies
        issue.book_copy.book.update_available_copies()

        # Check for pending reservations
        pending_reservations = BookReservation.objects.filter(
            book=issue.book_copy.book, status="pending",
            organization_id=issue.organization_id,
        ).order_by("reserved_date")

        if pending_reservations.exists():
            # Mark first reservation as available
            reservation = pending_reservations.first()
            reservation.status = "available"
            reservation.notified_date = date.today()
            reservation.expiry_date = date.today() + timedelta(days=3)
            reservation.save()

        return_serializer = BookIssueSerializer(issue)
        return Response(return_serializer.data)

    @action(detail=False, methods=["get"], permission_classes=[IsAuthenticated])
    def my_issues(self, request):
        """Get current user's book issues"""
        issues = scope_by_organization(BookIssue.objects.all(), request).filter(
            borrower=request.user
        ).order_by("-issued_date")

        # Filter by status if provided
        issue_status = request.query_params.get("issue_status")
        if issue_status == "active":
            issues = issues.filter(returned_date__isnull=True)
        elif issue_status == "returned":
            issues = issues.filter(returned_date__isnull=False)

        serializer = BookIssueSerializer(issues, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=["get"], permission_classes=[IsLibrarianOrAdmin])
    def overdue_list(self, request):
        """Get list of overdue books"""
        overdue_issues = scope_by_organization(BookIssue.objects.all(), request).filter(
            returned_date__isnull=True, due_date__lt=date.today()
        )

        serializer = BookIssueSerializer(overdue_issues, many=True)
        return Response(serializer.data)


class BookReservationViewSet(LibraryTenantMixin, viewsets.ModelViewSet):
    required_feature = 'library'
    """ViewSet for managing book reservations"""

    queryset = BookReservation.objects.all()
    serializer_class = BookReservationSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["book__title", "user__username", "user__email"]
    ordering_fields = ["reserved_date", "status"]
    ordering = ["-reserved_date"]

    def get_permissions(self):
        if self.action in ["create", "my_reservations", "reserve_book", "cancel_reservation",
                           "list", "retrieve"]:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsLibrarianOrAdmin]
        return super().get_permissions()

    def perform_create(self, serializer):
        organization = require_organization(self.request)
        school = get_school(organization)
        if is_staff_or_admin(self.request.user):
            user = serializer.validated_data.get("user") or self.request.user
            if not borrower_in_school(user, organization):
                raise ValidationError({"user": "User not found in this school."})
            serializer.save(organization=organization, school=school, user=user)
        else:
            # Members reserve for themselves only, always as a fresh 'pending' request.
            serializer.save(
                organization=organization,
                school=school,
                user=self.request.user,
                status="pending",
                notified_date=None,
                expiry_date=None,
                fulfilled_date=None,
                cancelled_date=None,
            )

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user

        # Non-staff users can only see their own reservations
        if not is_staff_or_admin(user):
            queryset = queryset.filter(user=user)
            return queryset

        # Filter by status
        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param)

        # Filter by user
        user_id = self.request.query_params.get("user")
        if user_id:
            queryset = queryset.filter(user_id=user_id)

        return queryset

    @action(detail=False, methods=["post"], permission_classes=[IsAuthenticated])
    def reserve_book(self, request):
        """Reserve a book"""
        book_id = request.data.get("book_id")

        try:
            book = scope_by_organization(Book.objects.all(), request).get(id=book_id)

            # Check if book has available copies
            if book.available_copies > 0:
                return Response(
                    {"error": "This book has available copies. Please issue directly."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Check if user already has pending reservation
            existing = BookReservation.objects.filter(
                book=book, user=request.user, status="pending"
            ).exists()

            if existing:
                return Response(
                    {"error": "You already have a pending reservation for this book"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Create reservation
            reservation = BookReservation.objects.create(
                organization=book.organization,
                school=book.school,
                book=book,
                user=request.user,
                status="pending",
            )

            serializer = BookReservationSerializer(reservation)
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        except (Book.DoesNotExist, ValueError, ValidationError, DjangoValidationError):
            return Response({"error": "Book not found"}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated])
    def cancel_reservation(self, request, pk=None):
        """Cancel a reservation"""
        reservation = self.get_object()

        # Check if user owns this reservation or is staff
        if reservation.user != request.user and not is_staff_or_admin(request.user):
            return Response(
                {"error": "You can only cancel your own reservations"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Check if already cancelled or fulfilled
        if reservation.status in ["cancelled", "fulfilled"]:
            return Response(
                {"error": f"Reservation is already {reservation.status}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        reservation.status = "cancelled"
        reservation.cancelled_date = date.today()
        reservation.save()

        serializer = BookReservationSerializer(reservation)
        return Response(serializer.data)

    @action(detail=False, methods=["get"], permission_classes=[IsAuthenticated])
    def my_reservations(self, request):
        """Get current user's reservations"""
        reservations = scope_by_organization(BookReservation.objects.all(), request).filter(
            user=request.user
        ).order_by("-reserved_date")

        # Filter by status if provided
        status_param = request.query_params.get("status")
        if status_param:
            reservations = reservations.filter(status=status_param)

        serializer = BookReservationSerializer(reservations, many=True)
        return Response(serializer.data)


class LibraryStatsViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ViewSet):
    required_feature = 'library'
    """ViewSet for library statistics"""

    permission_classes = [IsLibrarianOrAdmin]

    @action(detail=False, methods=["get"])
    def dashboard(self, request):
        """Get library dashboard statistics"""
        # Base querysets: always the caller's own school
        books_qs = scope_by_organization(Book.objects.all(), request)
        copies_qs = scope_by_organization(BookCopy.objects.all(), request)
        issues_qs = scope_by_organization(BookIssue.objects.all(), request)
        categories_qs = scope_by_organization(BookCategory.objects.all(), request)
        reservations_qs = scope_by_organization(BookReservation.objects.all(), request)

        # Calculate statistics
        stats = {
            "total_books": books_qs.filter(is_active=True).count(),
            "total_copies": copies_qs.filter(is_active=True).count(),
            "available_copies": copies_qs.filter(status="available", is_active=True).count(),
            "issued_copies": copies_qs.filter(status="issued").count(),
            "total_categories": categories_qs.filter(is_active=True).count(),
            "active_issues": issues_qs.filter(returned_date__isnull=True).count(),
            "overdue_issues": issues_qs.filter(
                returned_date__isnull=True, due_date__lt=date.today()
            ).count(),
            "pending_reservations": reservations_qs.filter(status="pending").count(),
            "total_fines": issues_qs.aggregate(total=Sum("fine_amount"))["total"]
            or Decimal("0.00"),
            "unpaid_fines": issues_qs.filter(fine_paid=False).aggregate(
                total=Sum("fine_amount")
            )["total"]
            or Decimal("0.00"),
        }

        serializer = LibraryStatsSerializer(stats)
        return Response(serializer.data)

    @action(detail=False, methods=["get"])
    def circulation_report(self, request):
        """Get circulation report"""
        days = int(request.query_params.get("days", 30))

        start_date = date.today() - timedelta(days=days)

        issues_qs = scope_by_organization(BookIssue.objects.all(), request).filter(
            issued_date__gte=start_date
        )

        circulation_stats = {
            "total_issues": issues_qs.count(),
            "total_returns": issues_qs.filter(returned_date__isnull=False).count(),
            "active_issues": issues_qs.filter(returned_date__isnull=True).count(),
            "period_days": days,
        }

        return Response(circulation_stats)

    @action(detail=False, methods=["get"])
    def popular_books(self, request):
        """Get most popular books by issue count"""
        limit = int(request.query_params.get("limit", 10))

        # Get books with issue counts (own school only)
        books_qs = scope_by_organization(Book.objects.all(), request).annotate(
            issue_count=Count("book_copies__issue_history")
        )

        popular_books = books_qs.filter(is_active=True).order_by("-issue_count")[:limit]

        data = [
            {
                "id": book.id,
                "title": book.title,
                "author": book.author,
                "issue_count": book.issue_count,
                "available_copies": book.available_copies,
            }
            for book in popular_books
        ]

        return Response(data)
