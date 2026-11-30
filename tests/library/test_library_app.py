import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import date, timedelta
from decimal import Decimal
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import UserProfile
from library.models import BookCategory, Book, BookCopy, BookIssue, BookReservation
from tenants.models import Organization, School

User = get_user_model()


@pytest.fixture
def api_client(organization):
    # The library is per school: every request names its school (the users
    # below belong to it). Anonymous reads are not allowed any more.
    client = APIClient()
    client.credentials(HTTP_X_ORG_SLUG=organization.slug)
    return client


def _profile(user, organization, role):
    profile = UserProfile(user=user, role=role, organization=organization)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()
    return profile


@pytest.fixture
def organization(db):
    return Organization.objects.create(
        name="Test Organization",
        slug="test-org",
        email="org@test.com",
    )


@pytest.fixture
def school(db, organization):
    return School.objects.create(
        organization=organization,
        name="Test School",
        short_name="TS",
        email="school@test.com",
    )


@pytest.fixture
def admin_user(db, organization):
    user = User.objects.create_user(
        username="admin",
        email="admin@test.com",
        password="admin123",
    )
    _profile(user, organization, "school_admin")
    return user


@pytest.fixture
def student_user(db, organization):
    user = User.objects.create_user(
        username="student",
        email="student@test.com",
        password="student123",
    )
    _profile(user, organization, "student")
    return user


@pytest.fixture
def book_category(db, organization, school):
    return BookCategory.objects.create(
        organization=organization,
        school=school,
        name="Science Fiction",
        description="Sci-fi books",
    )


@pytest.fixture
def book(db, organization, school, book_category):
    return Book.objects.create(
        organization=organization,
        school=school,
        category=book_category,
        title="The Hitchhiker's Guide to the Galaxy",
        author="Douglas Adams",
        isbn="9780345391803",
        publisher="Del Rey",
        total_copies=3,
        available_copies=3,
    )


@pytest.fixture
def book_copy(db, organization, school, book):
    return BookCopy.objects.create(
        organization=organization,
        school=school,
        book=book,
        accession_number="SCI-001",
        status="available",
    )


@pytest.mark.django_db
class TestBookCategoryModel:
    def test_create_book_category(self, organization, school):
        category = BookCategory.objects.create(
            organization=organization,
            school=school,
            name="Fantasy",
            description="Fantasy books",
        )
        assert category.id is not None
        assert category.name == "Fantasy"
        assert str(category) == f"Fantasy - {school.name}"

    def test_book_category_ordering(self, organization, school):
        cat1 = BookCategory.objects.create(
            organization=organization, school=school, name="Z Category"
        )
        cat2 = BookCategory.objects.create(
            organization=organization, school=school, name="A Category"
        )
        categories = list(BookCategory.objects.all())
        assert categories[0].name == "A Category"
        assert categories[1].name == "Z Category"


@pytest.mark.django_db
class TestBookModel:
    def test_create_book(self, book):
        assert book.id is not None
        assert book.title == "The Hitchhiker's Guide to the Galaxy"
        assert book.author == "Douglas Adams"
        assert str(book) == "The Hitchhiker's Guide to the Galaxy by Douglas Adams"

    def test_update_available_copies(self, book, book_copy):
        # Initially 3 available
        assert book.available_copies == 3

        # Issue a copy
        book_copy.status = "issued"
        book_copy.save()
        book.update_available_copies()

        # Should now be 2 available
        assert book.available_copies == 2


@pytest.mark.django_db
class TestBookCopyModel:
    def test_create_book_copy(self, book_copy):
        assert book_copy.id is not None
        assert book_copy.accession_number == "SCI-001"
        assert book_copy.status == "available"
        assert str(book_copy) == f"{book_copy.book.title} - SCI-001"


@pytest.mark.django_db
class TestBookIssueModel:
    def test_create_book_issue(self, organization, school, book_copy, student_user, admin_user):
        due_date = date.today() + timedelta(days=14)
        issue = BookIssue.objects.create(
            organization=organization,
            school=school,
            book_copy=book_copy,
            borrower=student_user,
            issued_by=admin_user,
            due_date=due_date,
        )
        assert issue.id is not None
        assert issue.borrower == student_user
        assert issue.is_overdue is False
        assert issue.overdue_days == 0

    def test_overdue_detection(self, organization, school, book_copy, student_user, admin_user):
        # Create issue with past due date
        past_date = date.today() - timedelta(days=5)
        issue = BookIssue.objects.create(
            organization=organization,
            school=school,
            book_copy=book_copy,
            borrower=student_user,
            issued_by=admin_user,
            due_date=past_date,
        )
        assert issue.is_overdue is True
        assert issue.overdue_days == 5

    def test_fine_calculation(self, organization, school, book_copy, student_user, admin_user):
        # Create overdue issue
        past_date = date.today() - timedelta(days=10)
        issue = BookIssue.objects.create(
            organization=organization,
            school=school,
            book_copy=book_copy,
            borrower=student_user,
            issued_by=admin_user,
            due_date=past_date,
        )

        # Calculate fine at Rs. 5 per day
        fine = issue.calculate_fine(fine_per_day=Decimal("5.00"))
        assert fine == Decimal("50.00")
        assert issue.fine_amount == Decimal("50.00")


@pytest.mark.django_db
class TestBookReservationModel:
    def test_create_reservation(self, organization, school, book, student_user):
        reservation = BookReservation.objects.create(
            organization=organization,
            school=school,
            book=book,
            user=student_user,
            status="pending",
        )
        assert reservation.id is not None
        assert reservation.status == "pending"
        assert str(reservation) == f"{book.title} - {student_user.username} (pending)"


@pytest.mark.django_db
class TestBookCategoryAPI:
    def test_list_categories(self, api_client, student_user, book_category):
        api_client.force_authenticate(user=student_user)
        response = api_client.get("/library/categories/")
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data["results"]) >= 1

    def test_create_category_requires_auth(self, api_client, organization, school):
        data = {
            "organization": str(organization.id),
            "school": str(school.id),
            "name": "New Category",
        }
        response = api_client.post("/library/categories/", data)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_create_category_as_admin(self, api_client, admin_user, organization, school):
        api_client.force_authenticate(user=admin_user)
        data = {
            "organization": str(organization.id),
            "school": str(school.id),
            "name": "New Category",
        }
        response = api_client.post("/library/categories/", data)
        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["name"] == "New Category"


@pytest.mark.django_db
class TestBookAPI:
    def test_list_books(self, api_client, student_user, book):
        api_client.force_authenticate(user=student_user)
        response = api_client.get("/library/books/")
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data["results"]) >= 1

    def test_get_book_detail(self, api_client, student_user, book):
        api_client.force_authenticate(user=student_user)
        response = api_client.get(f"/library/books/{book.id}/")
        assert response.status_code == status.HTTP_200_OK
        assert response.data["title"] == book.title

    def test_filter_books_by_category(self, api_client, student_user, book, book_category):
        api_client.force_authenticate(user=student_user)
        response = api_client.get(f"/library/books/?category={book_category.id}")
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data["results"]) >= 1


@pytest.mark.django_db
class TestBookIssueAPI:
    def test_issue_book_as_admin(
        self, api_client, admin_user, organization, school, book_copy, student_user
    ):
        api_client.force_authenticate(user=admin_user)
        data = {
            "book_copy_id": str(book_copy.id),
            "borrower_id": student_user.id,
            "days_to_issue": 14,
        }
        response = api_client.post("/library/issues/issue_book/", data)
        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["borrower"] == student_user.id

        # Verify book copy status updated
        book_copy.refresh_from_db()
        assert book_copy.status == "issued"

    def test_return_book_as_admin(
        self, api_client, admin_user, organization, school, book_copy, student_user
    ):
        # First issue a book
        due_date = date.today() + timedelta(days=14)
        issue = BookIssue.objects.create(
            organization=organization,
            school=school,
            book_copy=book_copy,
            borrower=student_user,
            issued_by=admin_user,
            due_date=due_date,
        )
        book_copy.status = "issued"
        book_copy.save()

        # Now return it
        api_client.force_authenticate(user=admin_user)
        response = api_client.post(f"/library/issues/{issue.id}/return_book/", {})
        assert response.status_code == status.HTTP_200_OK
        assert response.data["returned_date"] is not None

        # Verify book copy status updated
        book_copy.refresh_from_db()
        assert book_copy.status == "available"

    def test_my_issues(self, api_client, organization, school, book_copy, student_user, admin_user):
        # Create issue for student
        due_date = date.today() + timedelta(days=14)
        issue = BookIssue.objects.create(
            organization=organization,
            school=school,
            book_copy=book_copy,
            borrower=student_user,
            issued_by=admin_user,
            due_date=due_date,
        )

        # Student can view their own issues
        api_client.force_authenticate(user=student_user)
        response = api_client.get("/library/issues/my_issues/")
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) >= 1


@pytest.mark.django_db
class TestBookReservationAPI:
    def test_reserve_book(self, api_client, student_user, organization, school, book):
        # Make book unavailable
        book.available_copies = 0
        book.save()

        api_client.force_authenticate(user=student_user)
        data = {"book_id": str(book.id)}
        response = api_client.post("/library/reservations/reserve_book/", data)
        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["status"] == "pending"

    def test_cannot_reserve_available_book(self, api_client, student_user, book):
        # Book has available copies
        api_client.force_authenticate(user=student_user)
        data = {"book_id": str(book.id)}
        response = api_client.post("/library/reservations/reserve_book/", data)
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_cancel_reservation(self, api_client, student_user, organization, school, book):
        # Create reservation
        reservation = BookReservation.objects.create(
            organization=organization,
            school=school,
            book=book,
            user=student_user,
            status="pending",
        )

        # Cancel it
        api_client.force_authenticate(user=student_user)
        response = api_client.post(f"/library/reservations/{reservation.id}/cancel_reservation/")
        assert response.status_code == status.HTTP_200_OK
        assert response.data["status"] == "cancelled"


@pytest.mark.django_db
class TestLibraryStatsAPI:
    def test_dashboard_stats(
        self, api_client, admin_user, organization, school, book, book_copy
    ):
        api_client.force_authenticate(user=admin_user)
        response = api_client.get("/library/stats/dashboard/")
        assert response.status_code == status.HTTP_200_OK
        assert "total_books" in response.data
        assert "total_copies" in response.data
        assert "available_copies" in response.data
        assert response.data["total_books"] >= 1
