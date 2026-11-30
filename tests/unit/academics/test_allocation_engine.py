"""
Unit tests for the AllocationEngine (pure Python, no Django ORM required).

Tests cover:
- Validation of constraint parameters
- Simple mode (no gender balancing): round-robin allocation
- Gender-balanced mode: proportional distribution
- Sort orders: roll_number, alphabetical, random
- Single-student allocation (run_single)
- Edge cases: empty students, no capacity, overflow
- Statistics generation
"""

import pytest

from academics.allocation_engine import (
    PoolStudent,
    SectionSlot,
    AllocationAssignment,
    SectionStatistic,
    AllocationResult,
    AllocationEngine,
)


# =============================================================================
# Helpers
# =============================================================================

def make_students(specs):
    """
    Create PoolStudent list from compact specs.
    specs: list of (roll_number, first_name, last_name, gender)
    """
    return [
        PoolStudent(
            id=f'student-{i}',
            enrollment_id=f'enroll-{i}',
            gender=s[3],
            first_name=s[1],
            last_name=s[2],
            roll_number=s[0],
        )
        for i, s in enumerate(specs)
    ]


def make_sections(specs):
    """
    Create SectionSlot list from compact specs.
    specs: list of (name, capacity, current_strength)
    """
    return [
        SectionSlot(
            id=f'section-{i}',
            name=s[0],
            capacity=s[1],
            current_strength=s[2],
            available=s[1] - s[2],
        )
        for i, s in enumerate(specs)
    ]


def assignments_by_section(result: AllocationResult) -> dict[str, list[str]]:
    """Group student IDs by section name."""
    by_section: dict[str, list[str]] = {}
    for a in result.assignments:
        by_section.setdefault(a.section_name, []).append(a.student_id)
    return by_section


# =============================================================================
# Validation Tests
# =============================================================================

class TestAllocationValidation:
    def test_valid_defaults(self):
        students = make_students([('1', 'A', 'B', 'male')])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections)
        assert engine.validate() == []

    def test_invalid_gender_mode(self):
        students = make_students([('1', 'A', 'B', 'male')])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections, {'gender_mode': 'xyz'})
        errors = engine.validate()
        assert any('gender_mode' in e for e in errors)

    def test_invalid_sort_by(self):
        students = make_students([('1', 'A', 'B', 'male')])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections, {'sort_by': 'height'})
        errors = engine.validate()
        assert any('sort_by' in e for e in errors)

    def test_no_sections(self):
        students = make_students([('1', 'A', 'B', 'male')])
        engine = AllocationEngine(students, [])
        errors = engine.validate()
        assert any('No sections' in e for e in errors)

    def test_zero_capacity_sections(self):
        students = make_students([('1', 'A', 'B', 'male')])
        sections = make_sections([('A', 0, 0)])
        engine = AllocationEngine(students, sections)
        errors = engine.validate()
        assert any('zero' in e.lower() or 'no capacity' in e.lower() for e in errors)


# =============================================================================
# Simple Allocation Tests
# =============================================================================

class TestSimpleAllocation:
    def test_basic_round_robin(self):
        """Students distributed round-robin across sections."""
        students = make_students([
            ('1', 'Alice', 'A', 'female'),
            ('2', 'Bob', 'B', 'male'),
            ('3', 'Carol', 'C', 'female'),
            ('4', 'Dave', 'D', 'male'),
        ])
        sections = make_sections([('A', 30, 0), ('B', 30, 0)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 4
        assert len(result.unassigned) == 0
        by_section = assignments_by_section(result)
        # Each section gets 2 students
        assert len(by_section['A']) == 2
        assert len(by_section['B']) == 2

    def test_all_to_single_section(self):
        """All students go to one section when only one available."""
        students = make_students([
            ('1', 'A', 'X', 'male'),
            ('2', 'B', 'X', 'female'),
        ])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 2
        assert all(a.section_name == 'A' for a in result.assignments)

    def test_respects_capacity(self):
        """Students not placed in full sections."""
        students = make_students([
            ('1', 'A', 'X', 'male'),
            ('2', 'B', 'X', 'female'),
            ('3', 'C', 'X', 'male'),
        ])
        sections = make_sections([('A', 2, 1), ('B', 2, 0)])
        # A has 1 available, B has 2 available => total 3
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 3
        assert len(result.unassigned) == 0

        by_section = assignments_by_section(result)
        assert len(by_section.get('A', [])) <= 1  # A only has 1 spot
        assert len(by_section.get('B', [])) <= 2

    def test_overflow_unassigned(self):
        """Excess students become unassigned when capacity is full."""
        students = make_students([
            ('1', 'A', 'X', 'male'),
            ('2', 'B', 'X', 'female'),
            ('3', 'C', 'X', 'male'),
        ])
        sections = make_sections([('A', 1, 0), ('B', 1, 0)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 2
        assert len(result.unassigned) == 1
        assert any('could not be assigned' in w for w in result.warnings)

    def test_empty_students(self):
        """No students results in empty assignments."""
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine([], sections)
        result = engine.run()

        assert len(result.assignments) == 0
        assert len(result.unassigned) == 0

    def test_no_available_capacity(self):
        """All sections full returns all students unassigned."""
        students = make_students([('1', 'A', 'X', 'male')])
        sections = make_sections([('A', 10, 10)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 0
        assert len(result.unassigned) == 1
        assert any('full' in w.lower() for w in result.warnings)

    def test_skips_zero_capacity_section(self):
        """Sections with zero capacity are skipped with a warning."""
        students = make_students([('1', 'A', 'X', 'male')])
        sections = make_sections([('A', 0, 0), ('B', 30, 0)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 1
        assert result.assignments[0].section_name == 'B'
        assert any('no room layout' in w.lower() or 'zero capacity' in w.lower() for w in result.warnings)


# =============================================================================
# Sort Order Tests
# =============================================================================

class TestSortOrders:
    def test_roll_number_sort(self):
        """Students sorted by roll number (default)."""
        students = make_students([
            ('3', 'Carol', 'C', 'female'),
            ('1', 'Alice', 'A', 'female'),
            ('2', 'Bob', 'B', 'male'),
        ])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections, {'sort_by': 'roll_number'})
        result = engine.run()

        ids = [a.student_id for a in result.assignments]
        # Should be in roll_number order: student-1 (roll=1), student-2 (roll=2), student-0 (roll=3)
        assert ids == ['student-1', 'student-2', 'student-0']

    def test_alphabetical_sort(self):
        """Students sorted alphabetically by first name."""
        students = make_students([
            ('1', 'Charlie', 'Z', 'male'),
            ('2', 'Alice', 'Y', 'female'),
            ('3', 'Bob', 'X', 'male'),
        ])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections, {'sort_by': 'alphabetical'})
        result = engine.run()

        ids = [a.student_id for a in result.assignments]
        # Alphabetical: Alice, Bob, Charlie => student-1, student-2, student-0
        assert ids == ['student-1', 'student-2', 'student-0']

    def test_random_sort(self):
        """Random sort produces a valid allocation (all students assigned)."""
        students = make_students([
            ('1', 'A', 'X', 'male'),
            ('2', 'B', 'X', 'female'),
            ('3', 'C', 'X', 'male'),
        ])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections, {'sort_by': 'random'})
        result = engine.run()

        assert len(result.assignments) == 3
        assert len(result.unassigned) == 0

    def test_numeric_roll_number_awareness(self):
        """Roll numbers with mixed numeric/alpha sort correctly."""
        students = make_students([
            ('A10', 'X', 'X', 'male'),
            ('A2', 'Y', 'Y', 'female'),
            ('A1', 'Z', 'Z', 'male'),
        ])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections, {'sort_by': 'roll_number'})
        result = engine.run()

        ids = [a.student_id for a in result.assignments]
        # A1 < A2 < A10 (numeric awareness)
        assert ids == ['student-2', 'student-1', 'student-0']


# =============================================================================
# Gender-Balanced Allocation Tests
# =============================================================================

class TestGenderBalancedAllocation:
    def test_balanced_distribution(self):
        """Gender-balanced mode distributes each gender proportionally."""
        males = [('m' + str(i), f'M{i}', 'X', 'male') for i in range(4)]
        females = [('f' + str(i), f'F{i}', 'X', 'female') for i in range(4)]
        students = make_students(males + females)
        sections = make_sections([('A', 30, 0), ('B', 30, 0)])

        engine = AllocationEngine(students, sections, {'gender_mode': 'balanced'})
        result = engine.run()

        assert len(result.assignments) == 8
        assert len(result.unassigned) == 0

        by_section = assignments_by_section(result)
        # Each section should have roughly equal gender mix
        for section_name, student_ids in by_section.items():
            genders = [s.gender for s in students if s.id in student_ids]
            male_count = genders.count('male')
            female_count = genders.count('female')
            # Allow for rounding but should be close
            assert abs(male_count - female_count) <= 1

    def test_balanced_with_uneven_genders(self):
        """Handles uneven gender distribution (more males than females)."""
        specs = [
            ('1', 'M1', 'X', 'male'),
            ('2', 'M2', 'X', 'male'),
            ('3', 'M3', 'X', 'male'),
            ('4', 'F1', 'X', 'female'),
        ]
        students = make_students(specs)
        sections = make_sections([('A', 30, 0), ('B', 30, 0)])

        engine = AllocationEngine(students, sections, {'gender_mode': 'balanced'})
        result = engine.run()

        assert len(result.assignments) == 4
        assert len(result.unassigned) == 0

    def test_balanced_all_same_gender(self):
        """All students of same gender still distributed evenly."""
        specs = [
            ('1', 'M1', 'X', 'male'),
            ('2', 'M2', 'X', 'male'),
            ('3', 'M3', 'X', 'male'),
            ('4', 'M4', 'X', 'male'),
        ]
        students = make_students(specs)
        sections = make_sections([('A', 30, 0), ('B', 30, 0)])

        engine = AllocationEngine(students, sections, {'gender_mode': 'balanced'})
        result = engine.run()

        assert len(result.assignments) == 4
        by_section = assignments_by_section(result)
        assert len(by_section['A']) == 2
        assert len(by_section['B']) == 2

    def test_balanced_with_other_gender(self):
        """Students with 'other' gender are allocated too."""
        specs = [
            ('1', 'M1', 'X', 'male'),
            ('2', 'F1', 'X', 'female'),
            ('3', 'O1', 'X', 'other'),
        ]
        students = make_students(specs)
        sections = make_sections([('A', 30, 0)])

        engine = AllocationEngine(students, sections, {'gender_mode': 'balanced'})
        result = engine.run()

        assert len(result.assignments) == 3
        assert len(result.unassigned) == 0

    def test_balanced_overflow(self):
        """Gender-balanced with insufficient capacity handles overflow."""
        specs = [
            ('1', 'M1', 'X', 'male'),
            ('2', 'M2', 'X', 'male'),
            ('3', 'F1', 'X', 'female'),
            ('4', 'F2', 'X', 'female'),
            ('5', 'M3', 'X', 'male'),
        ]
        students = make_students(specs)
        sections = make_sections([('A', 2, 0), ('B', 2, 0)])

        engine = AllocationEngine(students, sections, {'gender_mode': 'balanced'})
        result = engine.run()

        assert len(result.assignments) == 4
        assert len(result.unassigned) == 1


# =============================================================================
# Single Student Allocation Tests
# =============================================================================

class TestSingleStudentAllocation:
    def test_single_student_assigned(self):
        """Single student goes to section with most capacity."""
        student = PoolStudent(
            id='s1', enrollment_id='e1',
            gender='male', first_name='John', last_name='Doe', roll_number='1'
        )
        sections = make_sections([('A', 30, 20), ('B', 30, 10)])
        engine = AllocationEngine([], sections)
        result = engine.run_single(student)

        assert len(result.assignments) == 1
        # B has 20 available, A has 10 available
        assert result.assignments[0].section_name == 'B'

    def test_single_student_no_capacity(self):
        """Single student with no capacity returns unassigned."""
        student = PoolStudent(
            id='s1', enrollment_id='e1',
            gender='male', first_name='John', last_name='Doe', roll_number='1'
        )
        sections = make_sections([('A', 10, 10)])
        engine = AllocationEngine([], sections)
        result = engine.run_single(student)

        assert len(result.assignments) == 0
        assert len(result.unassigned) == 1

    def test_single_student_balanced_mode(self):
        """Single student in balanced mode still gets assigned."""
        student = PoolStudent(
            id='s1', enrollment_id='e1',
            gender='female', first_name='Jane', last_name='Doe', roll_number='1'
        )
        sections = make_sections([('A', 30, 10), ('B', 30, 5)])
        engine = AllocationEngine([], sections, {'gender_mode': 'balanced'})
        result = engine.run_single(student)

        assert len(result.assignments) == 1
        assert len(result.unassigned) == 0


# =============================================================================
# Statistics Tests
# =============================================================================

class TestStatistics:
    def test_statistics_generated(self):
        """Statistics include all sections with correct counts."""
        students = make_students([
            ('1', 'A', 'X', 'male'),
            ('2', 'B', 'X', 'female'),
            ('3', 'C', 'X', 'male'),
        ])
        sections = make_sections([('A', 30, 5), ('B', 30, 10)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.statistics) == 2
        for stat in result.statistics:
            assert stat.capacity == 30
            assert stat.new_assignments >= 0
            assert stat.total_after == stat.current_strength + stat.new_assignments
            assert 0 <= stat.fill_pct <= 100

    def test_statistics_gender_counts(self):
        """Statistics include gender breakdown for new assignments."""
        students = make_students([
            ('1', 'M1', 'X', 'male'),
            ('2', 'F1', 'X', 'female'),
        ])
        sections = make_sections([('A', 30, 0)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        stat = result.statistics[0]
        assert stat.male + stat.female + stat.other == stat.new_assignments


# =============================================================================
# Constraints Applied Tests
# =============================================================================

class TestConstraintsApplied:
    def test_default_constraints(self):
        """Default constraints are recorded."""
        engine = AllocationEngine([], make_sections([('A', 30, 0)]))
        result = engine.run()
        assert result.constraints_applied == {
            'gender_mode': 'none',
            'sort_by': 'roll_number',
        }

    def test_custom_constraints_recorded(self):
        """Custom constraints are recorded in result."""
        engine = AllocationEngine(
            [], make_sections([('A', 30, 0)]),
            {'gender_mode': 'balanced', 'sort_by': 'alphabetical'}
        )
        result = engine.run()
        assert result.constraints_applied == {
            'gender_mode': 'balanced',
            'sort_by': 'alphabetical',
        }


# =============================================================================
# Three-Section Allocation Tests
# =============================================================================

class TestThreeSectionAllocation:
    def test_three_sections_even(self):
        """6 students across 3 sections = 2 each."""
        students = make_students([
            (str(i), f'S{i}', 'X', 'male' if i % 2 == 0 else 'female')
            for i in range(6)
        ])
        sections = make_sections([('A', 30, 0), ('B', 30, 0), ('C', 30, 0)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 6
        by_section = assignments_by_section(result)
        assert len(by_section) == 3
        assert all(len(v) == 2 for v in by_section.values())

    def test_three_sections_uneven_capacity(self):
        """Sections with different capacities get proportional allocation."""
        students = make_students([
            (str(i), f'S{i}', 'X', 'male') for i in range(10)
        ])
        # A has 5 available, B has 3 available, C has 2 available
        sections = make_sections([('A', 10, 5), ('B', 10, 7), ('C', 10, 8)])
        engine = AllocationEngine(students, sections)
        result = engine.run()

        assert len(result.assignments) == 10
        assert len(result.unassigned) == 0

        by_section = assignments_by_section(result)
        # A should get more than B, B more than C
        assert len(by_section.get('A', [])) >= len(by_section.get('B', []))
        assert len(by_section.get('B', [])) >= len(by_section.get('C', []))
