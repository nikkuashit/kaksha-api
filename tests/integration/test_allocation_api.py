"""
Integration tests for class-section inheritance and allocation API endpoints.

Tests cover:
- Pool students endpoint (GET /academics/grades/{id}/pool-students/)
- Allocation preview endpoint (POST /academics/grades/{id}/allocation-preview/)
- Allocation commit endpoint (POST /academics/grades/{id}/allocation-commit/)
- Create exams endpoint (POST /academics/grades/{id}/create-exams/)
- Subject overrides endpoint (GET/POST /academics/sections/{id}/subject-overrides/)
- Remove subject override endpoint (DELETE /academics/sections/{id}/subject-overrides/{id}/)
"""

import pytest
from rest_framework import status

from tests.factories import (
    AcademicYearFactory,
    GradeFactory,
    SectionFactory,
    StudentFactory,
    StudentEnrollmentFactory,
    SubjectFactory,
    ExamTypeFactory,
    ExamFactory,
    SectionSubjectOverrideFactory,
    RoomLayoutFactory,
    DeskFactory,
)


# =============================================================================
# Pool Students
# =============================================================================

@pytest.mark.django_db
@pytest.mark.integration
class TestPoolStudentsAPI:
    """Tests for GET /academics/grades/{id}/pool-students/"""

    def _create_grade_with_pool(self, num_pool=3, num_assigned=2):
        """Helper: grade with pool students and assigned students."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)
        section = SectionFactory(grade=grade, academic_year=ay, name='A')

        pool_enrollments = []
        for i in range(num_pool):
            student = StudentFactory(gender='male' if i % 2 == 0 else 'female')
            enrollment = StudentEnrollmentFactory(
                student=student,
                grade=grade,
                section=None,
                academic_year=ay,
                roll_number=str(i + 1),
            )
            pool_enrollments.append(enrollment)

        for i in range(num_assigned):
            student = StudentFactory()
            StudentEnrollmentFactory(
                student=student,
                grade=grade,
                section=section,
                academic_year=ay,
                roll_number=str(num_pool + i + 1),
            )

        return grade, section, pool_enrollments

    def test_pool_students_returns_unassigned(self, admin_client):
        """Pool students endpoint returns only students without section."""
        grade, section, pool = self._create_grade_with_pool(num_pool=3, num_assigned=2)

        response = admin_client.get(f'/academics/grades/{grade.id}/pool-students/')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['count'] == 3
        assert len(response.data['students']) == 3

    def test_pool_students_empty_when_all_assigned(self, admin_client):
        """Pool is empty when all students have sections."""
        grade, section, pool = self._create_grade_with_pool(num_pool=0, num_assigned=3)

        response = admin_client.get(f'/academics/grades/{grade.id}/pool-students/')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['count'] == 0
        assert response.data['students'] == []

    def test_pool_students_includes_student_info(self, admin_client):
        """Each pool student entry includes expected fields."""
        grade, section, pool = self._create_grade_with_pool(num_pool=1)

        response = admin_client.get(f'/academics/grades/{grade.id}/pool-students/')

        assert response.status_code == status.HTTP_200_OK
        student_data = response.data['students'][0]
        assert 'id' in student_data
        assert 'enrollment_id' in student_data
        assert 'first_name' in student_data
        assert 'last_name' in student_data
        assert 'gender' in student_data
        assert 'roll_number' in student_data

    def test_pool_students_requires_auth(self, api_client):
        """Endpoint requires authentication."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)

        response = api_client.get(f'/academics/grades/{grade.id}/pool-students/')

        assert response.status_code == status.HTTP_401_UNAUTHORIZED


# =============================================================================
# Allocation Preview
# =============================================================================

@pytest.mark.django_db
@pytest.mark.integration
class TestAllocationPreviewAPI:
    """Tests for POST /academics/grades/{id}/allocation-preview/"""

    def _create_grade_with_sections_and_pool(self, num_pool=4, num_sections=2, capacity_per_desk=2):
        """Helper: grade with multiple sections (each with layout) and pool students."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)

        sections = []
        for i in range(num_sections):
            layout = RoomLayoutFactory(rows=2, columns=2)
            for r in range(2):
                for c in range(2):
                    DeskFactory(room_layout=layout, row=r, column=c, capacity=capacity_per_desk)
            section = SectionFactory(
                grade=grade, academic_year=ay,
                name=chr(65 + i),  # A, B, C...
                room_layout=layout,
            )
            sections.append(section)

        pool_enrollments = []
        for i in range(num_pool):
            student = StudentFactory(
                gender='male' if i % 2 == 0 else 'female',
                first_name=f"Student{i}",
            )
            enrollment = StudentEnrollmentFactory(
                student=student,
                grade=grade,
                section=None,
                academic_year=ay,
                roll_number=str(i + 1),
            )
            pool_enrollments.append(enrollment)

        return grade, sections, pool_enrollments

    def test_preview_returns_assignments(self, admin_client):
        """Preview returns proposed assignments for all pool students."""
        grade, sections, pool = self._create_grade_with_sections_and_pool(num_pool=4)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {},
            format='json',
        )

        assert response.status_code == status.HTTP_200_OK
        assert len(response.data['assignments']) == 4
        assert response.data['statistics']['total_assigned'] == 4
        assert response.data['statistics']['total_unassigned'] == 0

    def test_preview_with_constraints(self, admin_client):
        """Preview with gender-balanced constraint returns valid response."""
        grade, sections, pool = self._create_grade_with_sections_and_pool(num_pool=4)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {'constraints': {'gender_mode': 'balanced', 'sort_by': 'roll_number'}},
            format='json',
        )

        assert response.status_code == status.HTTP_200_OK
        assert 'constraints_applied' in response.data
        assert response.data['constraints_applied']['gender_mode'] == 'balanced'
        assert len(response.data['assignments']) == 4

    def test_preview_overflow(self, admin_client):
        """Preview reports unassigned students when capacity exceeded."""
        # 2 sections × 4 desks × 1 capacity = 8 total seats, 12 students
        grade, sections, pool = self._create_grade_with_sections_and_pool(
            num_pool=12, num_sections=2, capacity_per_desk=1,
        )

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {},
            format='json',
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data['statistics']['total_assigned'] == 8  # 2 × 4 × 1
        assert response.data['statistics']['total_unassigned'] == 4
        assert len(response.data['unassigned']) == 4

    def test_preview_single_student(self, admin_client):
        """Preview in single-student mode allocates one student."""
        grade, sections, pool = self._create_grade_with_sections_and_pool(num_pool=3)
        target_enrollment = pool[0]

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {'student_ids': [str(target_enrollment.student_id)]},
            format='json',
        )

        assert response.status_code == status.HTTP_200_OK
        assert len(response.data['assignments']) == 1
        assert response.data['assignments'][0]['student_id'] == str(target_enrollment.student_id)

    def test_preview_no_sections_returns_error(self, admin_client):
        """Preview fails when grade has no active sections."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)
        student = StudentFactory()
        StudentEnrollmentFactory(
            student=student, grade=grade, section=None,
            academic_year=ay, roll_number='1',
        )

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {},
            format='json',
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'error' in response.data

    def test_preview_invalid_constraint_returns_error(self, admin_client):
        """Preview with invalid constraint returns 400."""
        grade, sections, pool = self._create_grade_with_sections_and_pool(num_pool=2)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {'constraints': {'gender_mode': 'invalid_mode'}},
            format='json',
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_preview_includes_statistics(self, admin_client):
        """Preview includes per-section statistics."""
        grade, sections, pool = self._create_grade_with_sections_and_pool(num_pool=4, num_sections=2)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {},
            format='json',
        )

        assert response.status_code == status.HTTP_200_OK
        stats = response.data['statistics']
        assert 'sections' in stats
        assert len(stats['sections']) == 2
        for s in stats['sections']:
            assert 'section_id' in s
            assert 'section_name' in s
            assert 'new_assignments' in s
            assert 'capacity' in s
            assert 'fill_pct' in s

    def test_preview_empty_pool(self, admin_client):
        """Preview with empty pool returns no assignments."""
        grade, sections, pool = self._create_grade_with_sections_and_pool(num_pool=0, num_sections=2)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {},
            format='json',
        )

        assert response.status_code == status.HTTP_200_OK
        assert len(response.data['assignments']) == 0


# =============================================================================
# Allocation Commit
# =============================================================================

@pytest.mark.django_db
@pytest.mark.integration
class TestAllocationCommitAPI:
    """Tests for POST /academics/grades/{id}/allocation-commit/"""

    def _create_grade_and_preview(self, admin_client, num_pool=4):
        """Helper: create grade, pool, get preview, return grade + assignments."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)

        sections = []
        for i in range(2):
            layout = RoomLayoutFactory(rows=2, columns=2)
            for r in range(2):
                for c in range(2):
                    DeskFactory(room_layout=layout, row=r, column=c, capacity=2)
            section = SectionFactory(
                grade=grade, academic_year=ay,
                name=chr(65 + i),
                room_layout=layout,
            )
            sections.append(section)

        for i in range(num_pool):
            student = StudentFactory(
                gender='male' if i % 2 == 0 else 'female',
            )
            StudentEnrollmentFactory(
                student=student,
                grade=grade,
                section=None,
                academic_year=ay,
                roll_number=str(i + 1),
            )

        # Get preview
        preview = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-preview/',
            {},
            format='json',
        )
        return grade, sections, preview.data['assignments']

    def test_commit_success(self, admin_client):
        """Commit updates enrollments and student.current_section."""
        grade, sections, assignments = self._create_grade_and_preview(admin_client, num_pool=4)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-commit/',
            {'assignments': assignments},
            format='json',
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data['updated'] == 4
        assert response.data['errors'] == []

    def test_commit_empty_assignments_returns_error(self, admin_client):
        """Commit with empty assignments returns 400."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-commit/',
            {'assignments': []},
            format='json',
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_commit_invalid_enrollment_returns_error(self, admin_client):
        """Commit with non-existent enrollment ID returns 400."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)
        section = SectionFactory(grade=grade, academic_year=ay, name='A')

        response = admin_client.post(
            f'/academics/grades/{grade.id}/allocation-commit/',
            {
                'assignments': [
                    {'enrollment_id': '00000000-0000-0000-0000-000000000000', 'section_id': str(section.id)}
                ]
            },
            format='json',
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'details' in response.data

    def test_commit_updates_student_current_section(self, admin_client):
        """After commit, Student.current_section is updated."""
        from academics.models import Student, StudentEnrollment

        grade, sections, assignments = self._create_grade_and_preview(admin_client, num_pool=2)

        admin_client.post(
            f'/academics/grades/{grade.id}/allocation-commit/',
            {'assignments': assignments},
            format='json',
        )

        # Verify enrollments now have sections
        for a in assignments:
            enrollment = StudentEnrollment.objects.get(id=a['enrollment_id'])
            assert enrollment.section is not None
            assert str(enrollment.section_id) == a['section_id']
            # Verify student's current_section matches
            assert str(enrollment.student.current_section_id) == a['section_id']

    def test_commit_pool_becomes_empty(self, admin_client):
        """After committing all pool students, pool is empty."""
        grade, sections, assignments = self._create_grade_and_preview(admin_client, num_pool=4)

        admin_client.post(
            f'/academics/grades/{grade.id}/allocation-commit/',
            {'assignments': assignments},
            format='json',
        )

        # Verify pool is now empty
        pool_response = admin_client.get(f'/academics/grades/{grade.id}/pool-students/')
        assert pool_response.data['count'] == 0


# =============================================================================
# Create Exams
# =============================================================================

@pytest.mark.django_db
@pytest.mark.integration
class TestCreateExamsAPI:
    """Tests for POST /academics/grades/{id}/create-exams/"""

    def _create_grade_with_subjects(self, num_subjects=3):
        """Helper: grade with subjects attached."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)
        subjects = []
        for i in range(num_subjects):
            subject = SubjectFactory()
            grade.subjects.add(subject)
            subjects.append(subject)
        return grade, subjects

    def test_create_exams_simplified_mode(self, admin_client):
        """Simplified mode creates grade-level exams for all subjects."""
        grade, subjects = self._create_grade_with_subjects(3)
        exam_type = ExamTypeFactory()

        response = admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {
                'exam_type_id': str(exam_type.id),
                'default_max_marks': 100,
            },
            format='json',
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data['created'] == 3
        assert response.data['skipped'] == 0
        assert len(response.data['exams']) == 3

    def test_create_exams_detailed_mode(self, admin_client):
        """Detailed mode creates exams with per-subject config."""
        grade, subjects = self._create_grade_with_subjects(3)
        exam_type = ExamTypeFactory()

        response = admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {
                'exam_type_id': str(exam_type.id),
                'exams': [
                    {'subject_id': str(subjects[0].id), 'max_marks': 100},
                    {'subject_id': str(subjects[1].id), 'max_marks': 50},
                ],
            },
            format='json',
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data['created'] == 2

    def test_create_exams_skips_duplicates(self, admin_client):
        """Duplicate exams are skipped, not errors."""
        grade, subjects = self._create_grade_with_subjects(3)
        exam_type = ExamTypeFactory()

        # Create first batch
        admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {'exam_type_id': str(exam_type.id)},
            format='json',
        )

        # Try to create again — should skip all
        response = admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {'exam_type_id': str(exam_type.id)},
            format='json',
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data['created'] == 0
        assert response.data['skipped'] == 3

    def test_create_exams_missing_exam_type(self, admin_client):
        """Missing exam_type_id returns 400."""
        grade, subjects = self._create_grade_with_subjects(1)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {},
            format='json',
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_create_exams_invalid_exam_type(self, admin_client):
        """Non-existent exam_type_id returns 404."""
        grade, subjects = self._create_grade_with_subjects(1)

        response = admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {'exam_type_id': '00000000-0000-0000-0000-000000000000'},
            format='json',
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_create_exams_response_includes_exam_info(self, admin_client):
        """Each created exam entry includes expected fields."""
        grade, subjects = self._create_grade_with_subjects(1)
        exam_type = ExamTypeFactory()

        response = admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {'exam_type_id': str(exam_type.id)},
            format='json',
        )

        assert response.status_code == status.HTTP_201_CREATED
        exam = response.data['exams'][0]
        assert 'id' in exam
        assert 'subject' in exam
        assert 'max_marks' in exam

    def test_create_exams_invalid_subject_in_detailed(self, admin_client):
        """Invalid subject_id in detailed mode is skipped."""
        grade, subjects = self._create_grade_with_subjects(1)
        exam_type = ExamTypeFactory()

        response = admin_client.post(
            f'/academics/grades/{grade.id}/create-exams/',
            {
                'exam_type_id': str(exam_type.id),
                'exams': [
                    {'subject_id': '00000000-0000-0000-0000-000000000000', 'max_marks': 100},
                ],
            },
            format='json',
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data['created'] == 0
        assert response.data['skipped'] == 1
        assert response.data['skipped_details'][0]['reason'] == 'Subject not found'


# =============================================================================
# Subject Overrides
# =============================================================================

@pytest.mark.django_db
@pytest.mark.integration
class TestSubjectOverridesAPI:
    """Tests for GET/POST /academics/sections/{id}/subject-overrides/"""

    def _create_section_with_subjects(self):
        """Helper: section with grade that has subjects."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)
        section = SectionFactory(grade=grade, academic_year=ay, name='A')
        subjects = []
        for name in ['Mathematics', 'Science', 'English']:
            s = SubjectFactory(name=name)
            grade.subjects.add(s)
            subjects.append(s)
        return section, grade, subjects

    def test_get_overrides_empty(self, admin_client):
        """GET returns empty list when no overrides exist."""
        section, grade, subjects = self._create_section_with_subjects()

        response = admin_client.get(
            f'/academics/sections/{section.id}/subject-overrides/'
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data['has_overrides'] is False
        assert response.data['overrides'] == []
        assert len(response.data['effective_subjects']) == 3

    def test_post_add_override(self, admin_client):
        """POST adds a subject override."""
        section, grade, subjects = self._create_section_with_subjects()
        extra_subject = SubjectFactory(name='Art')

        response = admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': str(extra_subject.id),
                'override_type': 'add',
                'reason': 'Special art program',
            },
            format='json',
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data['subject_name'] == 'Art'
        assert response.data['override_type'] == 'add'

    def test_post_exclude_override(self, admin_client):
        """POST excludes a grade subject from this section."""
        section, grade, subjects = self._create_section_with_subjects()

        response = admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': str(subjects[0].id),
                'override_type': 'exclude',
                'reason': 'Not needed for this section',
            },
            format='json',
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data['override_type'] == 'exclude'

    def test_post_override_updates_effective_subjects(self, admin_client):
        """After adding override, effective_subjects reflects the change."""
        section, grade, subjects = self._create_section_with_subjects()

        # Exclude Mathematics
        admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': str(subjects[0].id),
                'override_type': 'exclude',
            },
            format='json',
        )

        # Check effective subjects
        response = admin_client.get(
            f'/academics/sections/{section.id}/subject-overrides/'
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data['has_overrides'] is True
        effective_names = [s['name'] for s in response.data['effective_subjects']]
        assert subjects[0].name not in effective_names
        assert len(response.data['effective_subjects']) == 2

    def test_post_duplicate_override_returns_409(self, admin_client):
        """Duplicate override for same subject returns 409."""
        section, grade, subjects = self._create_section_with_subjects()

        admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': str(subjects[0].id),
                'override_type': 'exclude',
            },
            format='json',
        )

        response = admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': str(subjects[0].id),
                'override_type': 'exclude',
            },
            format='json',
        )

        assert response.status_code == status.HTTP_409_CONFLICT

    def test_post_invalid_override_type_returns_400(self, admin_client):
        """Invalid override_type returns 400."""
        section, grade, subjects = self._create_section_with_subjects()

        response = admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': str(subjects[0].id),
                'override_type': 'invalid',
            },
            format='json',
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_post_missing_subject_returns_400(self, admin_client):
        """Missing subject_id returns 400."""
        section, grade, subjects = self._create_section_with_subjects()

        response = admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {'override_type': 'add'},
            format='json',
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_post_nonexistent_subject_returns_404(self, admin_client):
        """Non-existent subject_id returns 404."""
        section, grade, subjects = self._create_section_with_subjects()

        response = admin_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': '00000000-0000-0000-0000-000000000000',
                'override_type': 'add',
            },
            format='json',
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_post_override_requires_admin(self, authenticated_client):
        """Regular authenticated user cannot create overrides."""
        section, grade, subjects = self._create_section_with_subjects()

        response = authenticated_client.post(
            f'/academics/sections/{section.id}/subject-overrides/',
            {
                'subject_id': str(subjects[0].id),
                'override_type': 'add',
            },
            format='json',
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_get_overrides_requires_auth(self, api_client):
        """GET overrides requires authentication."""
        section = SectionFactory()

        response = api_client.get(
            f'/academics/sections/{section.id}/subject-overrides/'
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED


# =============================================================================
# Remove Subject Override
# =============================================================================

@pytest.mark.django_db
@pytest.mark.integration
class TestRemoveSubjectOverrideAPI:
    """Tests for DELETE /academics/sections/{id}/subject-overrides/{override_id}/"""

    def test_delete_override_success(self, admin_client):
        """Admin can delete an existing override."""
        section = SectionFactory()
        subject = SubjectFactory()
        override = SectionSubjectOverrideFactory(
            section=section, subject=subject, override_type='add',
        )

        response = admin_client.delete(
            f'/academics/sections/{section.id}/subject-overrides/{override.id}/'
        )

        assert response.status_code == status.HTTP_200_OK
        assert 'removed' in response.data['message'].lower() or 'removed' in response.data.get('message', '').lower()

    def test_delete_nonexistent_override_returns_404(self, admin_client):
        """Deleting non-existent override returns 404."""
        section = SectionFactory()

        response = admin_client.delete(
            f'/academics/sections/{section.id}/subject-overrides/00000000-0000-0000-0000-000000000000/'
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_delete_override_requires_admin(self, authenticated_client):
        """Regular user cannot delete overrides."""
        section = SectionFactory()
        subject = SubjectFactory()
        override = SectionSubjectOverrideFactory(
            section=section, subject=subject, override_type='exclude',
        )

        response = authenticated_client.delete(
            f'/academics/sections/{section.id}/subject-overrides/{override.id}/'
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_delete_restores_effective_subjects(self, admin_client):
        """After deleting an exclude override, subject reappears in effective list."""
        ay = AcademicYearFactory(name='2025-26')
        grade = GradeFactory(academic_year=ay, number=5)
        section = SectionFactory(grade=grade, academic_year=ay, name='A')
        subject = SubjectFactory(name='Physics')
        grade.subjects.add(subject)

        # Add exclude override
        override = SectionSubjectOverrideFactory(
            section=section, subject=subject, override_type='exclude',
        )

        # Verify excluded
        response = admin_client.get(
            f'/academics/sections/{section.id}/subject-overrides/'
        )
        effective_names = [s['name'] for s in response.data['effective_subjects']]
        assert 'Physics' not in effective_names

        # Delete override
        admin_client.delete(
            f'/academics/sections/{section.id}/subject-overrides/{override.id}/'
        )

        # Verify restored
        response = admin_client.get(
            f'/academics/sections/{section.id}/subject-overrides/'
        )
        effective_names = [s['name'] for s in response.data['effective_subjects']]
        assert 'Physics' in effective_names
