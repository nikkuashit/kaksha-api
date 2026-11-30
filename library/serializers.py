from rest_framework import serializers

from accounts.permissions import is_staff_or_admin
from tenants.mixins import ensure_same_organization
from .models import BookCategory, Book, BookCopy, BookIssue, BookReservation
from django.contrib.auth import get_user_model
from datetime import date, timedelta
from decimal import Decimal

User = get_user_model()


class SameSchoolMixin:
    """
    `organization` / `school` are never taken from the client (the view sets
    them from the request). Foreign keys the client does send must point at
    rows of the caller's own school.
    """
    same_school_fields = ()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context.get("request")
        if request is not None:
            for field in self.same_school_fields:
                ensure_same_organization(request, attrs.get(field))
        return attrs


class BookCategorySerializer(SameSchoolMixin, serializers.ModelSerializer):
    """Serializer for book categories"""

    book_count = serializers.SerializerMethodField()

    class Meta:
        model = BookCategory
        fields = [
            "id",
            "organization",
            "school",
            "name",
            "description",
            "book_count",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "organization", "school", "created_at", "updated_at", "book_count"]

    def get_book_count(self, obj):
        """Get count of active books in this category"""
        return obj.books.filter(is_active=True).count()


class BookCopyListSerializer(serializers.ModelSerializer):
    """Minimal serializer for listing book copies"""

    class Meta:
        model = BookCopy
        fields = [
            "id",
            "accession_number",
            "status",
            "condition",
        ]


class BookSerializer(SameSchoolMixin, serializers.ModelSerializer):
    """Serializer for books"""
    same_school_fields = ("category",)

    category_name = serializers.CharField(source="category.name", read_only=True)
    copies = BookCopyListSerializer(many=True, read_only=True, source="book_copies")
    issued_count = serializers.SerializerMethodField()
    reservation_count = serializers.SerializerMethodField()

    class Meta:
        model = Book
        fields = [
            "id",
            "organization",
            "school",
            "category",
            "category_name",
            "title",
            "author",
            "isbn",
            "publisher",
            "publication_year",
            "edition",
            "language",
            "total_pages",
            "description",
            "cover_image",
            "total_copies",
            "available_copies",
            "issued_count",
            "reservation_count",
            "copies",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id", "organization", "school", "created_at", "updated_at",
            "issued_count", "reservation_count",
        ]

    def get_issued_count(self, obj):
        """Get count of currently issued copies"""
        return obj.book_copies.filter(status="issued").count()

    def get_reservation_count(self, obj):
        """Get count of pending reservations"""
        return obj.reservations.filter(status="pending").count()


class BookListSerializer(serializers.ModelSerializer):
    """Minimal serializer for listing books"""

    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Book
        fields = [
            "id",
            "title",
            "author",
            "isbn",
            "category_name",
            "total_copies",
            "available_copies",
            "cover_image",
        ]


class BookCopySerializer(SameSchoolMixin, serializers.ModelSerializer):
    """Serializer for book copies"""
    same_school_fields = ("book",)

    book_title = serializers.CharField(source="book.title", read_only=True)
    book_author = serializers.CharField(source="book.author", read_only=True)
    current_borrower = serializers.SerializerMethodField()

    class Meta:
        model = BookCopy
        fields = [
            "id",
            "organization",
            "school",
            "book",
            "book_title",
            "book_author",
            "accession_number",
            "status",
            "condition",
            "current_borrower",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "organization", "school", "created_at", "updated_at", "current_borrower"]

    def get_current_borrower(self, obj):
        """Get current borrower if book is issued"""
        request = self.context.get("request")
        if request is not None and not is_staff_or_admin(request.user):
            return None  # who borrowed a copy is not for students/parents
        if obj.status == "issued":
            current_issue = obj.issue_history.filter(returned_date__isnull=True).first()
            if current_issue:
                return {
                    "id": current_issue.borrower.id,
                    "username": current_issue.borrower.username,
                    "email": current_issue.borrower.email,
                }
        return None


class UserMinimalSerializer(serializers.ModelSerializer):
    """Minimal user serializer for nested relations"""

    class Meta:
        model = User
        ref_name = "LibraryUserMinimal"
        fields = ["id", "username", "email", "first_name", "last_name"]


class BookIssueSerializer(SameSchoolMixin, serializers.ModelSerializer):
    """Serializer for book issues"""
    same_school_fields = ("book_copy",)

    book_title = serializers.CharField(source="book_copy.book.title", read_only=True)
    book_author = serializers.CharField(source="book_copy.book.author", read_only=True)
    accession_number = serializers.CharField(source="book_copy.accession_number", read_only=True)
    borrower_details = UserMinimalSerializer(source="borrower", read_only=True)
    issued_by_details = UserMinimalSerializer(source="issued_by", read_only=True)
    returned_to_details = UserMinimalSerializer(source="returned_to", read_only=True)
    is_overdue = serializers.ReadOnlyField()
    overdue_days = serializers.ReadOnlyField()

    class Meta:
        model = BookIssue
        fields = [
            "id",
            "organization",
            "school",
            "book_copy",
            "book_title",
            "book_author",
            "accession_number",
            "borrower",
            "borrower_details",
            "issued_by",
            "issued_by_details",
            "issued_date",
            "due_date",
            "returned_date",
            "returned_to",
            "returned_to_details",
            "fine_amount",
            "fine_paid",
            "fine_paid_date",
            "is_overdue",
            "overdue_days",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "organization",
            "school",
            "issued_date",
            "created_at",
            "updated_at",
            "is_overdue",
            "overdue_days",
        ]

    def validate(self, data):
        """Validate issue data"""
        # Check if book copy is available
        if "book_copy" in data:
            book_copy = data["book_copy"]
            if book_copy.status != "available":
                raise serializers.ValidationError(
                    {"book_copy": f"This book copy is currently {book_copy.status}"}
                )

        # Ensure due_date is in the future
        if "due_date" in data:
            if data["due_date"] <= date.today():
                raise serializers.ValidationError(
                    {"due_date": "Due date must be in the future"}
                )

        return data


class IssueBookSerializer(serializers.Serializer):
    """Serializer for issuing a book"""

    book_copy_id = serializers.UUIDField()
    borrower_id = serializers.IntegerField()
    due_date = serializers.DateField(required=False)
    days_to_issue = serializers.IntegerField(default=14, min_value=1, max_value=90)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate_due_date(self, value):
        """Ensure due date is in future"""
        if value and value <= date.today():
            raise serializers.ValidationError("Due date must be in the future")
        return value

    def validate(self, data):
        """Calculate due_date if not provided"""
        if "due_date" not in data or data["due_date"] is None:
            data["due_date"] = date.today() + timedelta(days=data["days_to_issue"])
        return data


class ReturnBookSerializer(serializers.Serializer):
    """Serializer for returning a book"""

    returned_date = serializers.DateField(required=False)
    fine_paid = serializers.BooleanField(default=False)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        """Set returned_date to today if not provided"""
        if "returned_date" not in data or data["returned_date"] is None:
            data["returned_date"] = date.today()
        return data


class BookReservationSerializer(SameSchoolMixin, serializers.ModelSerializer):
    """Serializer for book reservations"""
    same_school_fields = ("book",)

    book_title = serializers.CharField(source="book.title", read_only=True)
    book_author = serializers.CharField(source="book.author", read_only=True)
    book_available_copies = serializers.IntegerField(
        source="book.available_copies", read_only=True
    )
    user_details = UserMinimalSerializer(source="user", read_only=True)

    class Meta:
        model = BookReservation
        fields = [
            "id",
            "organization",
            "school",
            "book",
            "book_title",
            "book_author",
            "book_available_copies",
            "user",
            "user_details",
            "reserved_date",
            "status",
            "notified_date",
            "expiry_date",
            "fulfilled_date",
            "cancelled_date",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "organization",
            "school",
            "reserved_date",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {"user": {"required": False}}

    def validate_book(self, value):
        """Validate that book can be reserved"""
        if value.available_copies > 0:
            raise serializers.ValidationError(
                "This book has available copies. Please issue directly instead of reserving."
            )
        return value


class LibraryStatsSerializer(serializers.Serializer):
    """Serializer for library statistics"""

    total_books = serializers.IntegerField()
    total_copies = serializers.IntegerField()
    available_copies = serializers.IntegerField()
    issued_copies = serializers.IntegerField()
    total_categories = serializers.IntegerField()
    active_issues = serializers.IntegerField()
    overdue_issues = serializers.IntegerField()
    pending_reservations = serializers.IntegerField()
    total_fines = serializers.DecimalField(max_digits=10, decimal_places=2)
    unpaid_fines = serializers.DecimalField(max_digits=10, decimal_places=2)
