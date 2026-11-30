from django.contrib import admin
from .models import BookCategory, Book, BookCopy, BookIssue, BookReservation


@admin.register(BookCategory)
class BookCategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "school", "is_active", "created_at"]
    list_filter = ["is_active", "school", "organization"]
    search_fields = ["name", "description"]
    ordering = ["name"]


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = [
        "title",
        "author",
        "isbn",
        "category",
        "total_copies",
        "available_copies",
        "school",
        "is_active",
    ]
    list_filter = ["category", "is_active", "school", "organization", "language"]
    search_fields = ["title", "author", "isbn", "publisher"]
    ordering = ["title"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(BookCopy)
class BookCopyAdmin(admin.ModelAdmin):
    list_display = [
        "accession_number",
        "book",
        "status",
        "condition",
        "school",
        "is_active",
    ]
    list_filter = ["status", "condition", "is_active", "school", "organization"]
    search_fields = ["accession_number", "book__title", "book__author"]
    ordering = ["accession_number"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(BookIssue)
class BookIssueAdmin(admin.ModelAdmin):
    list_display = [
        "book_copy",
        "borrower",
        "issued_date",
        "due_date",
        "returned_date",
        "fine_amount",
        "fine_paid",
        "school",
    ]
    list_filter = [
        "issued_date",
        "due_date",
        "returned_date",
        "fine_paid",
        "school",
        "organization",
    ]
    search_fields = [
        "book_copy__book__title",
        "borrower__username",
        "borrower__email",
        "book_copy__accession_number",
    ]
    ordering = ["-issued_date"]
    readonly_fields = ["issued_date", "created_at", "updated_at"]


@admin.register(BookReservation)
class BookReservationAdmin(admin.ModelAdmin):
    list_display = [
        "book",
        "user",
        "reserved_date",
        "status",
        "notified_date",
        "expiry_date",
        "school",
    ]
    list_filter = ["status", "reserved_date", "school", "organization"]
    search_fields = ["book__title", "user__username", "user__email"]
    ordering = ["-reserved_date"]
    readonly_fields = ["reserved_date", "created_at", "updated_at"]
