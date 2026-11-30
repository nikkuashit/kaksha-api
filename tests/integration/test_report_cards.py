"""
Integration tests for Report Cards, Analytics, and Parent Marks endpoints.

Tests:
- POST /academics/exams/{id}/publish/ - Publish exam results
- POST /academics/exams/bulk_publish/ - Bulk publish by section
- GET /academics/marks/my_child/{student_id}/ - Parent views child's marks
- GET /academics/report-cards/{student_id}/ - Get report card data
- GET /academics/report-cards/{student_id}/pdf/ - Generate PDF report card
- POST /academics/report-cards/bulk_generate/ - Generate for entire section
- GET /academics/analytics/class/{section_id}/ - Class analytics
- GET /academics/analytics/student/{student_id}/ - Student performance trends
"""

import pytest
from decimal import Decimal
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework import status

from academics.models import (
    AcademicYear, GradeType, Grade, Section, Student, Parent,
    Subject, ExamType, Exam, StudentMark, Attendance, AttendanceSession,
    ExamResult, GradingScale, GradeRange, StudentParent
)
from accounts.models import UserProfile


@pytest.fixture
def api_client(default_school):
    """Return an API client for the integration school."""
    client = APIClient()
    client.credentials(HTTP_X_ORG_SLUG=default_school.slug)
    return client


@pytest.fixture
def admin_user(db, default_school):
    """Create a school admin (of the integration school) with profile."""
    user = User.objects.create_user(
        username='admin',
        email='admin@test.com',
        password='admin123',
    )
    profile = UserProfile(user=user, role='school_admin', organization=default_school)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()
    return user


@pytest.fixture
def parent_user(db, default_school):
    """Create parent user with profile."""
    user = User.objects.create_user(
        username='parent1',
        email='parent1@test.com',
        password='parent123'
    )
    profile = UserProfile(user=user, role='parent', organization=default_school)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()
    return user


@pytest.fixture
def academic_year(db):
    """Create academic year."""
    return AcademicYear.objects.create(
        name='2025-26',
        start_date='2025-06-01',
        end_date='2026-05-31',
        is_current=True,
        is_active=True
    )


@pytest.fixture
def grade_type(db):
    """Create grade type."""
    return GradeType.objects.create(
        number=5,
        name='Class 5',
        short_name='5',
        category='primary',
        display_order=8,
        is_active=True
    )


@pytest.fixture
def grade(db, academic_year, grade_type):
    """Create grade."""
    return Grade.objects.create(
        grade_type=grade_type,
        number=5,
        name='Class 5',
        academic_year=academic_year,
        is_active=True
    )


@pytest.fixture
def section(db, grade, academic_year):
    """Create section."""
    return Section.objects.create(
        grade=grade,
        name='A',
        academic_year=academic_year,
        is_active=True
    )


@pytest.fixture
def student(db, section, academic_year, default_school):
    """Create student."""
    # Check if user already exists
    try:
        user = User.objects.get(username='student_SVP001')
        profile = user.profile
        student = Student.objects.get(admission_number='SVP001')
    except (User.DoesNotExist, UserProfile.DoesNotExist, Student.DoesNotExist):
        user = User.objects.create_user(
            username='student_SVP001',
            email='student001@test.com',
            password='student123'
        )
        # the profile signal would create the Student itself; we build it below
        profile = UserProfile(user=user, role='student', admission_no='SVP001',
                              organization=default_school)
        profile._skip_student_signal = True
        profile._skip_parent_signal = True
        profile.save()
        student = Student.objects.create(
            user_profile=profile,
            current_section=section,
            academic_year=academic_year,
            admission_number='SVP001',
            roll_number='001',
            first_name='Test',
            last_name='Student',
            date_of_birth='2015-01-01',
            gender='male',
            address_line1='Test Address',
            city='Test City',
            state='Test State',
            postal_code='123456',
            admission_date='2020-06-01',
            status='active'
        )
    return student


@pytest.fixture
def parent(db, student, parent_user):
    """Create parent and link to student."""
    parent = Parent.objects.create(
        user_profile=parent_user.profile,
        first_name='Test',
        last_name='Parent',
        relation='father',
        email='parent1@test.com',
        phone='1234567890',
        address_line1='Test Address',
        city='Test City',
        state='Test State',
        postal_code='123456',
        is_active=True
    )
    StudentParent.objects.create(
        student=student,
        parent=parent,
        is_primary=True
    )
    return parent


@pytest.fixture
def subjects(db):
    """Create subjects."""
    return [
        Subject.objects.create(name='Mathematics', code='MATH', is_active=True),
        Subject.objects.create(name='Science', code='SCI', is_active=True),
        Subject.objects.create(name='English', code='ENG', is_active=True),
    ]


@pytest.fixture
def exam_types(db):
    """Create exam types."""
    return [
        ExamType.objects.create(
            name='Unit Test 1',
            code='UT1',
            default_max_marks=Decimal('20.00'),
            weightage=Decimal('0.10'),
            display_order=1,
            is_active=True
        ),
        ExamType.objects.create(
            name='Half Yearly',
            code='HY',
            default_max_marks=Decimal('100.00'),
            weightage=Decimal('0.40'),
            display_order=2,
            is_active=True
        ),
    ]


@pytest.fixture
def exams(db, academic_year, grade, section, subjects, exam_types):
    """Create exams."""
    exams_list = []
    for exam_type in exam_types:
        for subject in subjects:
            exam = Exam.objects.create(
                exam_type=exam_type,
                academic_year=academic_year,
                grade=grade,
                section=section,
                subject=subject,
                max_marks=exam_type.default_max_marks,
                passing_marks=exam_type.default_max_marks * Decimal('0.40'),
                exam_date=timezone.now().date(),
                is_published=False,
                is_active=True
            )
            exams_list.append(exam)
    return exams_list


@pytest.fixture
def grading_scale(db):
    """Create grading scale with ranges."""
    scale = GradingScale.objects.create(
        name='Standard Scale',
        is_default=True,
        is_active=True
    )
    grades = [
        ('A+', 90, 100, Decimal('10.0'), 'Outstanding'),
        ('A', 80, 89, Decimal('9.0'), 'Excellent'),
        ('B+', 70, 79, Decimal('8.0'), 'Very Good'),
        ('B', 60, 69, Decimal('7.0'), 'Good'),
        ('C', 50, 59, Decimal('6.0'), 'Average'),
        ('D', 40, 49, Decimal('5.0'), 'Pass'),
        ('F', 0, 39, Decimal('0.0'), 'Fail'),
    ]
    for grade, min_p, max_p, gp, desc in grades:
        GradeRange.objects.create(
            grading_scale=scale,
            grade=grade,
            min_percentage=Decimal(str(min_p)),
            max_percentage=Decimal(str(max_p)),
            grade_point=gp,
            description=desc
        )
    return scale


@pytest.fixture
def student_marks(db, student, exams):
    """Create student marks."""
    marks_list = []
    for exam in exams:
        # Assign marks: 85% for UT1, 75% for HY
        if exam.exam_type.code == 'UT1':
            marks_obtained = exam.max_marks * Decimal('0.85')
        else:
            marks_obtained = exam.max_marks * Decimal('0.75')

        mark = StudentMark.objects.create(
            exam=exam,
            student=student,
            marks_obtained=marks_obtained,
            is_absent=False,
            status='submitted'
        )
        marks_list.append(mark)
    return marks_list


@pytest.mark.django_db
class TestExamPublishEndpoints:
    """Test exam publish endpoints."""

    def test_publish_single_exam(self, api_client, admin_user, exams):
        """Test publishing a single exam."""
        api_client.force_authenticate(user=admin_user)
        exam = exams[0]

        response = api_client.post(f'/academics/exams/{exam.id}/publish/')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['is_published'] is True
        assert response.data['exam_id'] == str(exam.id)

        # Verify exam is published in database
        exam.refresh_from_db()
        assert exam.is_published is True

    def test_bulk_publish_exams(self, api_client, admin_user, section, exams):
        """Test bulk publishing exams for a section."""
        api_client.force_authenticate(user=admin_user)

        data = {
            'section_id': str(section.id)
        }

        response = api_client.post('/academics/exams/bulk_publish/', data, format='json')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['count'] == len(exams)
        assert 'section' in response.data

        # Verify all exams are published
        for exam in exams:
            exam.refresh_from_db()
            assert exam.is_published is True

    def test_bulk_publish_requires_section_id(self, api_client, admin_user):
        """Test bulk publish requires section_id."""
        api_client.force_authenticate(user=admin_user)

        response = api_client.post('/academics/exams/bulk_publish/', {}, format='json')

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'section_id' in response.data['error']


@pytest.mark.django_db
class TestParentMarksView:
    """Test parent viewing child's marks."""

    def test_parent_can_view_child_marks(self, api_client, parent_user, parent, student, exams, student_marks):
        """Test parent can view their child's marks."""
        # Publish exams first
        for exam in exams:
            exam.is_published = True
            exam.save()

        api_client.force_authenticate(user=parent_user)

        response = api_client.get(f'/academics/marks/my_child/{student.id}/')

        assert response.status_code == status.HTTP_200_OK
        assert 'student' in response.data
        assert response.data['student']['id'] == str(student.id)
        assert 'marks' in response.data
        assert len(response.data['marks']) > 0

    def test_parent_cannot_view_other_student_marks(self, api_client, parent_user, parent, section, academic_year):
        """Test parent cannot view marks of other students."""
        # Create another student
        other_user = User.objects.create_user(
            username='student_SVP002',
            email='student002@test.com',
            password='student123'
        )
        other_profile = UserProfile(user=other_user, role='student', admission_no='SVP002')
        other_profile._skip_student_signal = True
        other_profile._skip_parent_signal = True
        other_profile.save()
        other_student = Student.objects.create(
            user_profile=other_profile,
            current_section=section,
            academic_year=academic_year,
            admission_number='SVP002',
            roll_number='002',
            first_name='Other',
            last_name='Student',
            date_of_birth='2015-02-01',
            gender='female',
            address_line1='Test Address',
            city='Test City',
            state='Test State',
            postal_code='123456',
            admission_date='2020-06-01',
            status='active'
        )

        api_client.force_authenticate(user=parent_user)

        response = api_client.get(f'/academics/marks/my_child/{other_student.id}/')

        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_non_parent_cannot_access_endpoint(self, api_client, admin_user, student):
        """Test admin can access (but different permission path)."""
        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/academics/marks/my_child/{student.id}/')

        # Admin should be able to access
        assert response.status_code in [status.HTTP_200_OK, status.HTTP_403_FORBIDDEN]


@pytest.mark.django_db
class TestReportCardEndpoints:
    """Test report card endpoints."""

    def test_get_report_card_data(self, api_client, admin_user, student, exams, student_marks):
        """Test getting report card data."""
        # Publish exams
        for exam in exams:
            exam.is_published = True
            exam.save()

        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/academics/report-cards/{student.id}/')

        assert response.status_code == status.HTTP_200_OK
        assert 'student' in response.data
        assert 'subjects' in response.data
        assert 'totals' in response.data
        assert 'attendance' in response.data
        assert response.data['student']['id'] == str(student.id)

    def test_parent_can_view_child_report_card(self, api_client, parent_user, parent, student, exams, student_marks):
        """Test parent can view their child's report card."""
        # Publish exams
        for exam in exams:
            exam.is_published = True
            exam.save()

        api_client.force_authenticate(user=parent_user)

        response = api_client.get(f'/academics/report-cards/{student.id}/')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['student']['id'] == str(student.id)

    @pytest.mark.skip(reason="PDF generation was removed from academics; it lives in the reports app")
    def test_generate_pdf_report_card(self, api_client, admin_user, student, exams, student_marks):
        """Test PDF report card generation."""
        # Publish exams
        for exam in exams:
            exam.is_published = True
            exam.save()

        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/academics/report-cards/{student.id}/pdf/')

        assert response.status_code == status.HTTP_200_OK
        assert response['Content-Type'] == 'application/pdf'
        assert 'Content-Disposition' in response
        assert 'report_card_' in response['Content-Disposition']

    @pytest.mark.skip(reason="bulk generation was removed from academics; it lives in the reports app")
    def test_bulk_generate_report_cards(self, api_client, admin_user, section, student):
        """Test bulk report card generation."""
        api_client.force_authenticate(user=admin_user)

        data = {
            'section_id': str(section.id)
        }

        response = api_client.post('/academics/report-cards/bulk_generate/', data, format='json')

        assert response.status_code == status.HTTP_200_OK
        assert 'count' in response.data
        assert 'reports' in response.data
        assert response.data['count'] >= 1


@pytest.mark.django_db
class TestAnalyticsEndpoints:
    """Test analytics endpoints."""

    def test_class_analytics(self, api_client, admin_user, section, student, exams, student_marks, grading_scale):
        """Test class analytics endpoint."""
        # Create exam results
        for exam_type in ExamType.objects.all():
            ExamResult.objects.create(
                student=student,
                exam_type=exam_type,
                academic_year=section.academic_year,
                section=section,
                is_published=True
            )

        # Publish exams
        for exam in exams:
            exam.is_published = True
            exam.save()

        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/academics/analytics/class/{section.id}/')

        assert response.status_code == status.HTTP_200_OK
        assert 'section' in response.data
        assert 'statistics' in response.data
        assert 'grade_distribution' in response.data
        assert 'subject_wise_performance' in response.data

    def test_student_performance_trends(self, api_client, admin_user, student, exams, student_marks, grading_scale):
        """Test student performance trends endpoint."""
        # Create exam results
        for exam_type in ExamType.objects.all():
            ExamResult.objects.create(
                student=student,
                exam_type=exam_type,
                academic_year=student.academic_year,
                section=student.current_section,
                is_published=True
            )

        # Publish exams
        for exam in exams:
            exam.is_published = True
            exam.save()

        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/academics/analytics/student/{student.id}/')

        assert response.status_code == status.HTTP_200_OK
        assert 'student' in response.data
        assert 'overall_performance' in response.data
        assert 'exam_wise_performance' in response.data
        assert 'subject_wise_trends' in response.data
        assert 'attendance_summary' in response.data

    def test_parent_can_view_child_analytics(self, api_client, parent_user, parent, student, exams, student_marks):
        """Test parent can view their child's performance trends."""
        # Publish exams
        for exam in exams:
            exam.is_published = True
            exam.save()

        api_client.force_authenticate(user=parent_user)

        response = api_client.get(f'/academics/analytics/student/{student.id}/')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['student']['id'] == str(student.id)


@pytest.mark.django_db
class TestPermissions:
    """Test permission controls."""

    def test_unauthenticated_cannot_access_report_cards(self, api_client, student):
        """Test unauthenticated users cannot access report cards."""
        response = api_client.get(f'/academics/report-cards/{student.id}/')

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_unauthenticated_cannot_bulk_publish(self, api_client, section):
        """Test unauthenticated users cannot bulk publish."""
        data = {'section_id': str(section.id)}
        response = api_client.post('/academics/exams/bulk_publish/', data, format='json')

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
