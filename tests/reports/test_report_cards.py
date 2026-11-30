"""
Tests for Report Card functionality (FR86-FR99)
"""

import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from decimal import Decimal

from academics.models import (
    Student, AcademicYear, Grade, Section, Subject, ExamType,
    Exam, StudentMark, Attendance, GradeType
)
from reports.models import ReportCard, ReportCardTemplate


@pytest.fixture
def api_client(org_a, make_client):
    """Authenticated school-admin client of School A."""
    return make_client(org_a, 'school_admin')


@pytest.fixture
def admin_user(api_client):
    """The school admin behind api_client."""
    return api_client.user


@pytest.fixture
def academic_year(db, org_a):
    """Create academic year."""
    return AcademicYear.objects.create(
        organization=org_a,
        name='2025-26',
        start_date='2025-04-01',
        end_date='2026-03-31',
        status='active',
        is_current=True
    )


@pytest.fixture
def grade(db, academic_year, org_a):
    """Create grade."""
    grade_type = GradeType.objects.create(
        organization=org_a,
        number=5,
        name='Class 5',
        short_name='5',
        category='primary'
    )
    return Grade.objects.create(
        grade_type=grade_type,
        number=5,
        name='Class 5',
        academic_year=academic_year
    )


@pytest.fixture
def section(db, grade, academic_year):
    """Create section."""
    return Section.objects.create(
        grade=grade,
        name='A',
        academic_year=academic_year
    )


@pytest.fixture
def student(db, section, academic_year, org_a):
    """Create student."""
    return Student.objects.create(
        organization=org_a,
        admission_number='SVP25001',
        first_name='John',
        last_name='Doe',
        date_of_birth='2015-01-01',
        gender='male',
        address_line1='123 Main St',
        city='Test City',
        state='Test State',
        postal_code='12345',
        admission_date='2020-04-01',
        current_section=section,
        academic_year=academic_year,
        status='active'
    )


@pytest.fixture
def subject(db, org_a):
    """Create subject."""
    return Subject.objects.create(
        organization=org_a,
        name='Mathematics',
        code='MATH',
        is_active=True
    )


@pytest.fixture
def exam_type(db, org_a):
    """Create exam type."""
    return ExamType.objects.create(
        organization=org_a,
        name='Term 1',
        code='T1',
        default_max_marks=Decimal('100.00')
    )


@pytest.fixture
def exam(db, exam_type, grade, subject, academic_year):
    """Create exam."""
    return Exam.objects.create(
        exam_type=exam_type,
        academic_year=academic_year,
        grade=grade,
        subject=subject,
        max_marks=Decimal('100.00'),
        passing_marks=Decimal('40.00')
    )


@pytest.fixture
def student_mark(db, exam, student):
    """Create student mark."""
    return StudentMark.objects.create(
        exam=exam,
        student=student,
        marks_obtained=Decimal('85.00'),
        is_absent=False
    )


@pytest.fixture
def report_card_template(db, org_a):
    """Create report card template."""
    return ReportCardTemplate.objects.create(
        organization=org_a,
        name='Standard Template',
        description='Standard report card template',
        is_default=True,
        is_active=True,
        show_attendance=True,
        show_remarks=True,
        show_class_teacher_comments=True,
        show_grades=True,
        show_ranks=True,
        show_percentages=True
    )


@pytest.mark.django_db
class TestReportCardTemplate:
    """Test report card template model and API."""

    def test_create_template(self, report_card_template):
        """Test creating a report card template."""
        assert report_card_template.name == 'Standard Template'
        assert report_card_template.is_default is True
        assert report_card_template.is_active is True

    def test_only_one_default_template(self, db, report_card_template, org_a):
        """Test that only one template can be default (per school)."""
        new_template = ReportCardTemplate.objects.create(
            organization=org_a,
            name='New Template',
            is_default=True
        )
        report_card_template.refresh_from_db()
        assert report_card_template.is_default is False
        assert new_template.is_default is True

    def test_list_templates(self, api_client, admin_user, report_card_template):
        """Test listing report card templates."""
        response = api_client.get('/reports/report-card-templates/')
        assert response.status_code == 200
        assert len(response.data) > 0


@pytest.mark.django_db
class TestReportCard:
    """Test report card generation and management."""

    def test_create_report_card(
        self, student, academic_year, section, exam_type,
        report_card_template, admin_user
    ):
        """Test creating a report card."""
        report_card = ReportCard.objects.create(
            student=student,
            academic_year=academic_year,
            section=section,
            term='Term 1',
            template=report_card_template,
            total_marks=Decimal('85.00'),
            max_marks=Decimal('100.00'),
            percentage=Decimal('85.00'),
            overall_grade='A',
            attendance_percentage=Decimal('95.00'),
            days_present=95,
            total_days=100,
            generated_by=admin_user
        )
        report_card.exam_types.add(exam_type)

        assert report_card.student == student
        assert report_card.percentage == Decimal('85.00')
        assert report_card.overall_grade == 'A'
        assert report_card.is_published is False

    def test_publish_report_card(
        self, student, academic_year, section, exam_type,
        report_card_template, admin_user
    ):
        """Test publishing a report card."""
        report_card = ReportCard.objects.create(
            student=student,
            academic_year=academic_year,
            section=section,
            term='Term 1',
            template=report_card_template,
            generated_by=admin_user
        )
        report_card.exam_types.add(exam_type)

        assert report_card.is_published is False
        report_card.publish()
        assert report_card.is_published is True
        assert report_card.published_at is not None

    def test_generate_report_card_api(
        self, api_client, admin_user, student, academic_year,
        exam_type, report_card_template, student_mark
    ):
        """Test report card generation via API."""

        data = {
            'student_id': str(student.id),
            'academic_year_id': str(academic_year.id),
            'term': 'Term 1',
            'exam_type_ids': [str(exam_type.id)],
            'class_teacher_remarks': 'Good performance',
            'principal_remarks': 'Keep it up',
            'publish': False
        }

        response = api_client.post('/reports/report-cards/generate/', data, format='json')
        assert response.status_code == 201
        assert response.data['count'] >= 1

        # Verify report card was created
        report_cards = ReportCard.objects.filter(student=student, term='Term 1')
        assert report_cards.exists()

    def test_bulk_generate_report_cards(
        self, api_client, admin_user, section, academic_year,
        exam_type, student, report_card_template, student_mark
    ):
        """Test bulk report card generation for entire section."""

        data = {
            'section_id': str(section.id),
            'academic_year_id': str(academic_year.id),
            'term': 'Term 1',
            'exam_type_ids': [str(exam_type.id)],
            'class_teacher_remarks': 'Good performance',
            'publish': False
        }

        response = api_client.post('/reports/report-cards/generate/', data, format='json')
        assert response.status_code == 201
        assert response.data['count'] >= 1

    def test_class_performance_analytics(
        self, api_client, admin_user, section, academic_year,
        student, exam_type, report_card_template
    ):
        """Test class performance analytics endpoint."""
        # Create report card first
        report_card = ReportCard.objects.create(
            student=student,
            academic_year=academic_year,
            section=section,
            term='Term 1',
            template=report_card_template,
            percentage=Decimal('85.00'),
            generated_by=admin_user
        )
        report_card.exam_types.add(exam_type)


        params = {
            'section': str(section.id),
            'academic_year': str(academic_year.id),
            'term': 'Term 1'
        }

        response = api_client.get('/reports/report-cards/class-performance/', params)
        assert response.status_code == 200
        assert 'average_percentage' in response.data
        assert 'total_students' in response.data

    def test_student_trend_analytics(
        self, api_client, admin_user, student, academic_year,
        section, exam_type, report_card_template
    ):
        """Test student performance trend endpoint."""
        # Create report cards for different terms
        for term in ['Term 1', 'Term 2']:
            report_card = ReportCard.objects.create(
                student=student,
                academic_year=academic_year,
                section=section,
                term=term,
                template=report_card_template,
                percentage=Decimal('85.00'),
                generated_by=admin_user
            )
            report_card.exam_types.add(exam_type)


        params = {
            'student': str(student.id),
            'academic_year': str(academic_year.id)
        }

        response = api_client.get('/reports/report-cards/student-trend/', params)
        assert response.status_code == 200
        assert 'trend_data' in response.data
        assert len(response.data['trend_data']) >= 2
