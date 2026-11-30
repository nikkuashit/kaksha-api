import uuid
from django.db import models
from django.contrib.auth import get_user_model
from decimal import Decimal
from datetime import date

User = get_user_model()


class BookCategory(models.Model):
    """Book category for organizing library catalog"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "tenants.Organization", on_delete=models.CASCADE, related_name="book_categories"
    )
    school = models.ForeignKey(
        "tenants.School", on_delete=models.CASCADE, related_name="book_categories"
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Book Category"
        verbose_name_plural = "Book Categories"
        ordering = ["name"]
        unique_together = [["organization", "school", "name"]]

    def __str__(self):
        return f"{self.name} - {self.school.name}"


class Book(models.Model):
    """Book master record in library catalog"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "tenants.Organization", on_delete=models.CASCADE, related_name="books"
    )
    school = models.ForeignKey(
        "tenants.School", on_delete=models.CASCADE, related_name="books"
    )
    category = models.ForeignKey(
        BookCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="books"
    )
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255)
    isbn = models.CharField(max_length=17, blank=True)  # ISBN-13 format
    publisher = models.CharField(max_length=255, blank=True)
    publication_year = models.PositiveIntegerField(null=True, blank=True)
    edition = models.CharField(max_length=50, blank=True)
    language = models.CharField(max_length=50, default="English")
    total_pages = models.PositiveIntegerField(null=True, blank=True)
    description = models.TextField(blank=True)
    cover_image = models.ImageField(upload_to="library/covers/", null=True, blank=True)
    total_copies = models.PositiveIntegerField(default=1)
    available_copies = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Book"
        verbose_name_plural = "Books"
        ordering = ["title"]
        indexes = [
            models.Index(fields=["isbn"]),
            models.Index(fields=["title"]),
            models.Index(fields=["author"]),
        ]

    def __str__(self):
        return f"{self.title} by {self.author}"

    def update_available_copies(self):
        """Update available copies based on issued copies"""
        issued_count = self.book_copies.filter(status="issued").count()
        self.available_copies = max(0, self.total_copies - issued_count)
        self.save(update_fields=["available_copies"])


class BookCopy(models.Model):
    """Individual physical copy of a book with unique accession number"""

    STATUS_CHOICES = [
        ("available", "Available"),
        ("issued", "Issued"),
        ("lost", "Lost"),
        ("damaged", "Damaged"),
        ("under_repair", "Under Repair"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "tenants.Organization", on_delete=models.CASCADE, related_name="book_copies"
    )
    school = models.ForeignKey(
        "tenants.School", on_delete=models.CASCADE, related_name="book_copies"
    )
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="book_copies")
    accession_number = models.CharField(max_length=50)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="available")
    condition = models.CharField(
        max_length=20,
        choices=[
            ("excellent", "Excellent"),
            ("good", "Good"),
            ("fair", "Fair"),
            ("poor", "Poor"),
        ],
        default="good",
    )
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Book Copy"
        verbose_name_plural = "Book Copies"
        ordering = ["accession_number"]
        unique_together = [["organization", "school", "accession_number"]]

    def __str__(self):
        return f"{self.book.title} - {self.accession_number}"


class BookIssue(models.Model):
    """Record of book issuance to a borrower"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "tenants.Organization", on_delete=models.CASCADE, related_name="book_issues"
    )
    school = models.ForeignKey(
        "tenants.School", on_delete=models.CASCADE, related_name="book_issues"
    )
    book_copy = models.ForeignKey(
        BookCopy, on_delete=models.CASCADE, related_name="issue_history"
    )
    borrower = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="borrowed_books"
    )
    issued_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="books_issued"
    )
    issued_date = models.DateField(auto_now_add=True)
    due_date = models.DateField()
    returned_date = models.DateField(null=True, blank=True)
    returned_to = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="books_received",
    )
    fine_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    fine_paid = models.BooleanField(default=False)
    fine_paid_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Book Issue"
        verbose_name_plural = "Book Issues"
        ordering = ["-issued_date"]
        indexes = [
            models.Index(fields=["borrower", "returned_date"]),
            models.Index(fields=["due_date"]),
        ]

    def __str__(self):
        status = "Returned" if self.returned_date else "Issued"
        return f"{self.book_copy.book.title} - {self.borrower.username} ({status})"

    @property
    def is_overdue(self):
        """Check if book is overdue"""
        if self.returned_date:
            return False
        return date.today() > self.due_date

    @property
    def overdue_days(self):
        """Calculate number of days overdue"""
        if not self.is_overdue:
            return 0
        return (date.today() - self.due_date).days

    def calculate_fine(self, fine_per_day=Decimal("5.00")):
        """Calculate fine based on overdue days"""
        if self.is_overdue or (self.returned_date and self.returned_date > self.due_date):
            if self.returned_date:
                days_late = (self.returned_date - self.due_date).days
            else:
                days_late = self.overdue_days

            if days_late > 0:
                self.fine_amount = Decimal(str(days_late)) * fine_per_day
                self.save(update_fields=["fine_amount"])
        return self.fine_amount


class BookReservation(models.Model):
    """Book reservation for currently issued books"""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("available", "Available"),
        ("fulfilled", "Fulfilled"),
        ("cancelled", "Cancelled"),
        ("expired", "Expired"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "tenants.Organization", on_delete=models.CASCADE, related_name="book_reservations"
    )
    school = models.ForeignKey(
        "tenants.School", on_delete=models.CASCADE, related_name="book_reservations"
    )
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="reservations")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="book_reservations")
    reserved_date = models.DateField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    notified_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    fulfilled_date = models.DateField(null=True, blank=True)
    cancelled_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Book Reservation"
        verbose_name_plural = "Book Reservations"
        ordering = ["-reserved_date"]
        indexes = [
            models.Index(fields=["book", "status"]),
            models.Index(fields=["user", "status"]),
        ]

    def __str__(self):
        return f"{self.book.title} - {self.user.username} ({self.status})"
