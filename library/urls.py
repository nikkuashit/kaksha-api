from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    BookCategoryViewSet,
    BookViewSet,
    BookCopyViewSet,
    BookIssueViewSet,
    BookReservationViewSet,
    LibraryStatsViewSet,
)

router = DefaultRouter()
router.register(r"categories", BookCategoryViewSet, basename="book-category")
router.register(r"books", BookViewSet, basename="book")
router.register(r"book-copies", BookCopyViewSet, basename="book-copy")
router.register(r"issues", BookIssueViewSet, basename="book-issue")
router.register(r"reservations", BookReservationViewSet, basename="book-reservation")
router.register(r"stats", LibraryStatsViewSet, basename="library-stats")

urlpatterns = [
    path("", include(router.urls)),
]
