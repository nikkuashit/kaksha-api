"""
Allocation Engine — Constraint-based student distribution across sections.

Pure Python module (no Django ORM). Accepts DTOs and returns allocation results.
The view layer converts ORM objects to DTOs and persists results.

Algorithm:
1. Validate: Check sections exist, have capacity
2. Sort: Sort students by chosen criteria (roll_number, alphabetical, random)
3. Calculate targets: Proportional to available capacity, optionally per-gender
4. Distribute: Round-robin across sections, respecting capacity hard constraint
5. Generate statistics: Per-section breakdown with gender counts
"""

from __future__ import annotations

import math
import random as random_module
import re
from dataclasses import dataclass, field


# =============================================================================
# Data Transfer Objects
# =============================================================================

@dataclass
class PoolStudent:
    id: str             # student UUID
    enrollment_id: str  # enrollment UUID
    gender: str         # 'male', 'female', 'other'
    first_name: str
    last_name: str
    roll_number: str


@dataclass
class SectionSlot:
    id: str             # section UUID
    name: str           # e.g., "A"
    capacity: int       # from room layout (total seats)
    current_strength: int  # already assigned students
    available: int      # capacity - current_strength


@dataclass
class AllocationAssignment:
    enrollment_id: str
    student_id: str
    section_id: str
    section_name: str


@dataclass
class SectionStatistic:
    section_id: str
    section_name: str
    current_strength: int
    new_assignments: int
    total_after: int
    capacity: int
    fill_pct: float
    male: int
    female: int
    other: int


@dataclass
class AllocationResult:
    assignments: list[AllocationAssignment] = field(default_factory=list)
    unassigned: list[PoolStudent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    statistics: list[SectionStatistic] = field(default_factory=list)
    constraints_applied: dict = field(default_factory=dict)


# =============================================================================
# Sort Helpers (reuse same pattern as seating_engine.py)
# =============================================================================

_NUMERIC_RE = re.compile(r'(\d+)')


def _roll_number_sort_key(student: PoolStudent):
    """Sort by roll number with numeric awareness."""
    rn = student.roll_number or ''
    parts = _NUMERIC_RE.split(rn)
    key = []
    for part in parts:
        if part.isdigit():
            key.append((0, int(part), ''))
        else:
            key.append((1, 0, part.lower()))
    if not key:
        key = [(2, 999999, '')]
    return (key, student.last_name.lower(), student.first_name.lower())


def _alphabetical_sort_key(student: PoolStudent):
    """Sort by first name, then last name."""
    return (student.first_name.lower(), student.last_name.lower())


# =============================================================================
# AllocationEngine
# =============================================================================

class AllocationEngine:
    """
    Constraint-based student allocation across sections.

    Usage:
        engine = AllocationEngine(students, sections, constraints)
        errors = engine.validate()
        if errors:
            return errors
        result = engine.run()        # batch mode
        result = engine.run_single(student)  # single-student mode

    Constraints dict:
        {
            "gender_mode": "none" | "balanced",
            "sort_by": "roll_number" | "alphabetical" | "random"
        }
    """

    VALID_GENDER_MODES = ('none', 'balanced')
    VALID_SORT_BY = ('roll_number', 'alphabetical', 'random')

    def __init__(
        self,
        students: list[PoolStudent],
        sections: list[SectionSlot],
        constraints: dict | None = None,
    ):
        self.students = list(students)
        self.sections = list(sections)
        self.constraints = constraints or {}
        self.gender_mode = self.constraints.get('gender_mode', 'none')
        self.sort_by = self.constraints.get('sort_by', 'roll_number')

    def validate(self) -> list[str]:
        """Validate inputs. Returns list of error messages (empty = valid)."""
        errors = []

        if self.gender_mode not in self.VALID_GENDER_MODES:
            errors.append(
                f"Invalid gender_mode '{self.gender_mode}'. "
                f"Valid options: {', '.join(self.VALID_GENDER_MODES)}"
            )

        if self.sort_by not in self.VALID_SORT_BY:
            errors.append(
                f"Invalid sort_by '{self.sort_by}'. "
                f"Valid options: {', '.join(self.VALID_SORT_BY)}"
            )

        if not self.sections:
            errors.append("No sections configured for this grade.")

        # Check for sections with valid capacity
        valid_sections = [s for s in self.sections if s.capacity > 0]
        if self.sections and not valid_sections:
            errors.append("All sections have zero or no capacity.")

        return errors

    def run(self) -> AllocationResult:
        """Execute batch allocation — distribute all pool students across sections."""
        warnings = []

        # Filter to sections with available capacity
        available_sections = [s for s in self.sections if s.available > 0]
        skipped_sections = [s for s in self.sections if s.available <= 0]

        # Warn about skipped sections
        for s in self.sections:
            if s.capacity <= 0:
                warnings.append(f"Section {s.name} has no room layout or zero capacity — skipped.")
            elif s.available <= 0:
                warnings.append(f"Section {s.name} is already full ({s.current_strength}/{s.capacity}) — skipped.")

        if not available_sections:
            return AllocationResult(
                unassigned=list(self.students),
                warnings=warnings + ["No sections with available capacity."],
                constraints_applied=self._applied_constraints(),
            )

        # Sort students
        sorted_students = self._sort_students(self.students)

        # Calculate total available capacity
        total_available = sum(s.available for s in available_sections)

        if total_available < len(sorted_students):
            warnings.append(
                f"{len(sorted_students) - total_available} student(s) could not be assigned "
                f"— total capacity exceeded."
            )

        # Allocate based on gender mode
        if self.gender_mode == 'balanced':
            assignments, unassigned = self._allocate_gender_balanced(
                sorted_students, available_sections
            )
        else:
            assignments, unassigned = self._allocate_simple(
                sorted_students, available_sections
            )

        # Generate statistics
        statistics = self._generate_statistics(assignments, available_sections)

        return AllocationResult(
            assignments=assignments,
            unassigned=unassigned,
            warnings=warnings,
            statistics=statistics,
            constraints_applied=self._applied_constraints(),
        )

    def run_single(self, student: PoolStudent) -> AllocationResult:
        """Find best-fit section for a single student."""
        warnings = []
        available_sections = [s for s in self.sections if s.available > 0]

        if not available_sections:
            return AllocationResult(
                unassigned=[student],
                warnings=["No sections with available capacity."],
                constraints_applied=self._applied_constraints(),
            )

        if self.gender_mode == 'balanced':
            best = self._pick_gender_balanced(student, available_sections)
        else:
            # Pick section with most available capacity
            best = max(available_sections, key=lambda s: s.available)

        assignment = AllocationAssignment(
            enrollment_id=student.enrollment_id,
            student_id=student.id,
            section_id=best.id,
            section_name=best.name,
        )

        statistics = self._generate_statistics([assignment], available_sections)

        return AllocationResult(
            assignments=[assignment],
            unassigned=[],
            warnings=warnings,
            statistics=statistics,
            constraints_applied=self._applied_constraints(),
        )

    # -------------------------------------------------------------------------
    # Private — sorting
    # -------------------------------------------------------------------------

    def _sort_students(self, students: list[PoolStudent]) -> list[PoolStudent]:
        """Sort students by the configured criteria."""
        if self.sort_by == 'random':
            shuffled = list(students)
            random_module.shuffle(shuffled)
            return shuffled
        elif self.sort_by == 'alphabetical':
            return sorted(students, key=_alphabetical_sort_key)
        else:  # roll_number (default)
            return sorted(students, key=_roll_number_sort_key)

    # -------------------------------------------------------------------------
    # Private — simple allocation (no gender balancing)
    # -------------------------------------------------------------------------

    def _allocate_simple(
        self,
        students: list[PoolStudent],
        sections: list[SectionSlot],
    ) -> tuple[list[AllocationAssignment], list[PoolStudent]]:
        """Round-robin allocation proportional to available capacity."""
        assignments: list[AllocationAssignment] = []
        unassigned: list[PoolStudent] = []

        # Track remaining capacity per section
        remaining = {s.id: s.available for s in sections}

        # Sort sections by available capacity descending for fair distribution
        section_order = sorted(sections, key=lambda s: s.available, reverse=True)

        # Round-robin index
        idx = 0
        for student in students:
            placed = False
            attempts = 0
            while attempts < len(section_order):
                section = section_order[idx % len(section_order)]
                if remaining[section.id] > 0:
                    assignments.append(AllocationAssignment(
                        enrollment_id=student.enrollment_id,
                        student_id=student.id,
                        section_id=section.id,
                        section_name=section.name,
                    ))
                    remaining[section.id] -= 1
                    idx += 1
                    placed = True
                    break
                idx += 1
                attempts += 1

            if not placed:
                unassigned.append(student)

        return assignments, unassigned

    # -------------------------------------------------------------------------
    # Private — gender-balanced allocation
    # -------------------------------------------------------------------------

    def _allocate_gender_balanced(
        self,
        students: list[PoolStudent],
        sections: list[SectionSlot],
    ) -> tuple[list[AllocationAssignment], list[PoolStudent]]:
        """Allocate with gender balancing — distribute each gender proportionally."""
        assignments: list[AllocationAssignment] = []
        unassigned: list[PoolStudent] = []

        # Partition by gender
        males = [s for s in students if s.gender == 'male']
        females = [s for s in students if s.gender == 'female']
        others = [s for s in students if s.gender not in ('male', 'female')]

        total = len(students)
        if total == 0:
            return assignments, unassigned

        # Calculate per-section gender targets based on proportional distribution
        remaining = {s.id: s.available for s in sections}
        total_available = sum(remaining.values())

        # Calculate targets per section for each gender
        section_targets = {}
        for section in sections:
            ratio = section.available / total_available if total_available > 0 else 0
            section_targets[section.id] = {
                'male': math.floor(len(males) * ratio),
                'female': math.floor(len(females) * ratio),
                'other': math.floor(len(others) * ratio),
            }

        # Distribute males round-robin respecting targets
        section_order = sorted(sections, key=lambda s: s.available, reverse=True)

        for gender_label, gender_students in [('male', males), ('female', females), ('other', others)]:
            idx = 0
            for student in gender_students:
                placed = False
                attempts = 0
                while attempts < len(section_order):
                    section = section_order[idx % len(section_order)]
                    target = section_targets[section.id][gender_label]
                    if remaining[section.id] > 0 and target > 0:
                        assignments.append(AllocationAssignment(
                            enrollment_id=student.enrollment_id,
                            student_id=student.id,
                            section_id=section.id,
                            section_name=section.name,
                        ))
                        remaining[section.id] -= 1
                        section_targets[section.id][gender_label] -= 1
                        idx += 1
                        placed = True
                        break
                    idx += 1
                    attempts += 1

                if not placed:
                    # Overflow: try any section with capacity
                    overflow_placed = False
                    for section in section_order:
                        if remaining[section.id] > 0:
                            assignments.append(AllocationAssignment(
                                enrollment_id=student.enrollment_id,
                                student_id=student.id,
                                section_id=section.id,
                                section_name=section.name,
                            ))
                            remaining[section.id] -= 1
                            overflow_placed = True
                            break
                    if not overflow_placed:
                        unassigned.append(student)

        return assignments, unassigned

    # -------------------------------------------------------------------------
    # Private — single student best-fit (gender balanced)
    # -------------------------------------------------------------------------

    def _pick_gender_balanced(
        self,
        student: PoolStudent,
        sections: list[SectionSlot],
    ) -> SectionSlot:
        """Pick the section that best balances gender for a single student."""
        # For single student, pick the section where this gender is most underrepresented
        # relative to the section's overall composition. Since we don't have current
        # gender counts in the DTO, fall back to most available capacity.
        # The view layer can enrich SectionSlot with gender counts if needed.
        return max(sections, key=lambda s: s.available)

    # -------------------------------------------------------------------------
    # Private — statistics
    # -------------------------------------------------------------------------

    def _generate_statistics(
        self,
        assignments: list[AllocationAssignment],
        sections: list[SectionSlot],
    ) -> list[SectionStatistic]:
        """Generate per-section statistics from assignments."""
        # Count assignments per section
        section_counts: dict[str, dict] = {}
        for section in sections:
            section_counts[section.id] = {
                'section': section,
                'new': 0,
                'male': 0,
                'female': 0,
                'other': 0,
            }

        # Build student gender lookup
        student_gender = {}
        for s in self.students:
            student_gender[s.id] = s.gender

        for assignment in assignments:
            sid = assignment.section_id
            if sid in section_counts:
                section_counts[sid]['new'] += 1
                gender = student_gender.get(assignment.student_id, 'other')
                if gender in ('male', 'female', 'other'):
                    section_counts[sid][gender] += 1

        stats = []
        for sid, data in section_counts.items():
            section = data['section']
            total_after = section.current_strength + data['new']
            fill_pct = round((total_after / section.capacity * 100), 1) if section.capacity > 0 else 0
            stats.append(SectionStatistic(
                section_id=sid,
                section_name=section.name,
                current_strength=section.current_strength,
                new_assignments=data['new'],
                total_after=total_after,
                capacity=section.capacity,
                fill_pct=fill_pct,
                male=data['male'],
                female=data['female'],
                other=data['other'],
            ))

        return stats

    # -------------------------------------------------------------------------
    # Private — helpers
    # -------------------------------------------------------------------------

    def _applied_constraints(self) -> dict:
        return {
            'gender_mode': self.gender_mode,
            'sort_by': self.sort_by,
        }
