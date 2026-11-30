"""
Unit tests for the id_cards app's PDF generator.
"""
import pytest

from tests.factories import StudentFactory, StudentPhotoFactory
from id_cards.pdf_generator import IDCardPDFGenerator


@pytest.mark.django_db
@pytest.mark.unit
class TestIDCardPDFGenerator:
    def test_generate_single_returns_valid_pdf(self):
        student = StudentFactory()
        generator = IDCardPDFGenerator()

        buffer = generator.generate_single(student)
        data = buffer.getvalue()

        assert data.startswith(b'%PDF-')
        assert len(data) > 0

    def test_generate_single_handles_missing_photo(self):
        """Students with no approved StudentPhoto should still render (placeholder)."""
        student = StudentFactory()
        assert student.get_current_photo() is None

        generator = IDCardPDFGenerator()
        buffer = generator.generate_single(student)

        assert buffer.getvalue().startswith(b'%PDF-')

    def test_generate_single_with_photo(self):
        student = StudentFactory()
        StudentPhotoFactory(student=student, is_current=True, status='approved')

        generator = IDCardPDFGenerator()
        buffer = generator.generate_single(student)

        assert buffer.getvalue().startswith(b'%PDF-')

    def test_generate_bulk_returns_valid_pdf_for_multiple_students(self):
        students = [StudentFactory() for _ in range(3)]
        generator = IDCardPDFGenerator()

        buffer = generator.generate_bulk(students)
        data = buffer.getvalue()

        assert data.startswith(b'%PDF-')
        assert len(data) > 0

    def test_generate_bulk_paginates_beyond_one_sheet(self):
        """More students than fit on one grid page (8) should still produce one valid PDF."""
        students = [StudentFactory() for _ in range(10)]
        generator = IDCardPDFGenerator()

        buffer = generator.generate_bulk(students)
        data = buffer.getvalue()

        assert data.startswith(b'%PDF-')
