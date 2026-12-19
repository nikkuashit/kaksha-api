"""
PDF Generation Service for Report Cards
Uses reportlab to generate print-ready report card PDFs
"""

import os
from datetime import datetime
from decimal import Decimal
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, cm
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph,
    Spacer, Image, PageBreak, KeepTogether
)
from reportlab.pdfgen import canvas

from academics.models import Student, StudentMark, Exam, Attendance, AcademicYear
from kaksha.branding_assets import authority_parts, branding_version, get_logo_image, get_theme
from kaksha.pdf_text import safe_para, safe_text
from .models import ReportCard, ReportCardTemplate


def _get_theme_color(default='#2d3748'):
    """
    Fetch the school's primary brand color from ThemeConfig so report cards
    automatically match the site's branding (single auto theme - no
    per-template color picker UI).
    """
    try:
        from config.models import ThemeConfig
        theme = ThemeConfig.objects.first()
        if theme and theme.primary_color:
            return theme.primary_color
    except Exception:
        pass
    return default


def branding_tag(report_card):
    """Version of the school's logo/signatures, for cached-PDF keys."""
    return branding_version(getattr(report_card.student, 'organization', None))


def resolve_board_language(report_card, board=None, language=None):
    """Explicit args win; otherwise the school's SchoolSettings; otherwise generic/en."""
    from .board_layouts import BOARDS, LANGUAGES
    if board not in BOARDS or language not in LANGUAGES:
        try:
            from academics.models import SchoolSettings
            org_id = getattr(report_card.student, 'organization_id', None)
            ss = SchoolSettings.all_objects.filter(organization_id=org_id).first() if org_id else None
        except Exception:
            ss = None
        if board not in BOARDS:
            board = getattr(ss, 'report_card_board', None) or 'generic'
        if language not in LANGUAGES:
            language = getattr(ss, 'report_card_language', None) or 'en'
    return board, language


class ReportCardPDFGenerator:
    """Generate report card PDFs using reportlab."""

    @staticmethod
    def _school_default(report_card):
        """This school's default template (made on the spot if it has none), never another school's."""
        org = report_card.student.organization
        template = ReportCardTemplate.all_objects.filter(organization=org, is_default=True, is_active=True).first()
        if template is None:
            template = ReportCardTemplate.all_objects.create(
                organization=org, name='Standard Report Card', is_default=True, is_active=True)
        return template

    def __init__(self, report_card, template=None, board=None, language=None):
        """
        Initialize PDF generator.

        Args:
            report_card: ReportCard instance
            template: ReportCardTemplate instance (optional, uses default if not provided)
            board: 'generic' | 'cbse' | 'icse' | 'state'; defaults to the school's
                SchoolSettings.report_card_board
            language: 'en' | 'en_hi'; defaults to SchoolSettings.report_card_language
        """
        self.report_card = report_card
        self.board, self.language = resolve_board_language(report_card, board, language)
        self.template = template or report_card.template or self._school_default(report_card)

        self.student = report_card.student
        self.academic_year = report_card.academic_year
        self.section = report_card.section

        # Page setup
        self.page_size = A4 if self.template.page_size == 'A4' else letter
        self.width, self.height = self.page_size

        # Theme color, pulled automatically from the school's branding
        # School theme colour if the school chose one, else the previous default accent.
        self.theme = get_theme(getattr(self.student, 'organization', None), default=_get_theme_color())
        self.theme_color = self.theme.primary_hex

        self._stripe = self.theme.tint if self.theme.custom else colors.HexColor('#f7fafc')

        # Styles
        self.styles = getSampleStyleSheet()
        self._setup_custom_styles()

    def _setup_custom_styles(self):
        """Setup custom paragraph styles."""
        theme_color = colors.HexColor(self.theme_color)

        self.styles.add(ParagraphStyle(
            name='SchoolName',
            parent=self.styles['Heading1'],
            fontSize=18,
            textColor=self.theme.ink if self.theme.custom else theme_color,
            alignment=TA_CENTER,
            spaceAfter=6,
            fontName='Helvetica-Bold'
        ))

        self.styles.add(ParagraphStyle(
            name='ReportCardTitle',
            parent=self.styles['Heading2'],
            fontSize=14,
            textColor=colors.HexColor('#2d3748'),
            alignment=TA_CENTER,
            spaceAfter=12,
            fontName='Helvetica-Bold'
        ))

        self.styles.add(ParagraphStyle(
            name='StudentInfo',
            parent=self.styles['Normal'],
            fontSize=10,
            textColor=colors.black,
            alignment=TA_LEFT,
            spaceAfter=6
        ))

        self.styles.add(ParagraphStyle(
            name='SectionHeader',
            parent=self.styles['Heading3'],
            fontSize=12,
            textColor=colors.HexColor('#2d3748'),
            alignment=TA_LEFT,
            spaceAfter=8,
            fontName='Helvetica-Bold',
            borderWidth=1,
            borderColor=self.theme.primary if self.theme.custom else colors.HexColor('#cbd5e0'),
            borderPadding=4,
            backColor=self.theme.tint if self.theme.custom else colors.HexColor('#edf2f7')
        ))

        self.styles.add(ParagraphStyle(
            name='Remarks',
            parent=self.styles['Normal'],
            fontSize=9,
            textColor=colors.black,
            alignment=TA_LEFT,
            spaceAfter=6,
            leading=12
        ))

    def generate(self):
        """
        Generate the report card PDF.

        Returns:
            ContentFile: PDF file content
        """
        buffer = BytesIO()

        # Create PDF document
        doc = SimpleDocTemplate(
            buffer,
            pagesize=self.page_size,
            rightMargin=0.75*inch,
            leftMargin=0.75*inch,
            topMargin=0.75*inch,
            bottomMargin=0.75*inch,
            title=f"Report Card - {self.student.full_name}"
        )

        story = self.build_story()

        # Build PDF
        doc.build(story)

        # Get PDF content
        pdf_content = buffer.getvalue()
        buffer.close()

        return ContentFile(pdf_content, name=self._generate_filename())

    def build_story(self):
        """
        Build the list of flowables for this student's report card, without
        creating its own document/buffer. Reused both by `generate()` (single
        report card) and `generate_combined_pdf()` (many students combined
        into one document via PageBreak, so bulk generation needs no PDF
        merge library).
        """
        if self.board != 'generic' or self.language != 'en':
            from .board_layouts import build_board_story
            return build_board_story(self)

        story = []

        # Header
        story.extend(self._build_header())
        story.append(Spacer(1, 0.2*inch))

        # Student Information
        story.extend(self._build_student_info())
        story.append(Spacer(1, 0.2*inch))

        # Academic Performance
        story.extend(self._build_marks_table())
        story.append(Spacer(1, 0.2*inch))

        # Attendance
        if self.template.show_attendance:
            story.extend(self._build_attendance_section())
            story.append(Spacer(1, 0.15*inch))

        # Summary
        story.extend(self._build_summary())
        story.append(Spacer(1, 0.2*inch))

        # Remarks
        if self.template.show_remarks or self.template.show_class_teacher_comments:
            story.extend(self._build_remarks())
            story.append(Spacer(1, 0.2*inch))

        # Signatures
        story.extend(self._build_signatures())

        return story

    def _build_header(self):
        """Build header with school logo and title."""
        elements = []

        # School name (from settings or SchoolSettings model)
        from academics.models import SchoolSettings
        school_settings = None
        try:
            school_settings = SchoolSettings.objects.first()
        except Exception:
            school_settings = None
        school_name = school_settings.school_name if school_settings else "School Name"

        # Logo (school identity logo)
        if self.template.show_school_logo:
            logo = get_logo_image(getattr(self.student, 'organization', None), 0.9*inch, 0.9*inch)
            if logo is not None:
                logo.hAlign = 'CENTER'
                elements.append(logo)
                elements.append(Spacer(1, 0.05*inch))

        elements.append(Paragraph(safe_text(school_name), self.styles['SchoolName']))
        elements.append(Paragraph("ACADEMIC REPORT CARD", self.styles['ReportCardTitle']))
        if self.theme.custom:
            from reportlab.platypus import HRFlowable
            elements.append(HRFlowable(width='100%', thickness=2, color=self.theme.primary,
                                       spaceBefore=4, spaceAfter=4))
        elements.append(Paragraph(
            f"Academic Year: {safe_text(self.academic_year.name)} | {safe_text(self.report_card.term)}",
            self.styles['StudentInfo']
        ))

        return elements

    def _build_student_info(self):
        """Build student information section."""
        elements = []

        data = [
            ['Student Name:', self.student.full_name, 'Admission No:', self.student.admission_number],
            ['Class/Section:', self.section.full_name if self.section else 'N/A',
             'Roll Number:', self.student.roll_number or 'N/A'],
            ['Date of Birth:', self.student.date_of_birth.strftime('%d-%m-%Y'),
             'Gender:', self.student.gender.capitalize()],
        ]

        table = Table(data, colWidths=[1.5*inch, 2.5*inch, 1.5*inch, 2*inch])
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('BACKGROUND', (0, 0), (0, -1), self._stripe),
            ('BACKGROUND', (2, 0), (2, -1), self._stripe),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))

        elements.append(table)
        return elements

    def _build_marks_table(self):
        """Build marks table with subject-wise performance."""
        elements = []

        elements.append(Paragraph("ACADEMIC PERFORMANCE", self.styles['SectionHeader']))
        elements.append(Spacer(1, 0.1*inch))

        # Get all marks for this report card
        exam_types = self.report_card.exam_types.all()
        from .exam_scope import exams_for_section
        exams = exams_for_section(self.academic_year, exam_types, self.section).select_related('subject', 'exam_type').order_by('subject__name')

        # Build table header
        header = ['Subject']
        show_grades = self.template.show_grades
        show_percentages = self.template.show_percentages

        # A report card covers the whole academic year: one marks column per exam type. With more than two exam
        # types the per-exam % and grade columns are left out (Total % and Overall grade stay) so the table fits.
        exam_types = list(exam_types)
        compact = len(exam_types) > 2
        per_type_pct = show_percentages and not compact
        per_type_grade = show_grades and not compact

        for exam_type in exam_types:
            header.append(f"{exam_type.name}\nMarks")
            if per_type_pct:
                header.append("%")
            if per_type_grade:
                header.append("Grade")

        if show_percentages:
            header.append("Total %")
        if show_grades:
            header.append("Overall\nGrade")
        if self.template.show_ranks:
            header.append("Rank")

        from academics.analytics import GradeLookup
        grade_lookup = GradeLookup(self.student.organization_id)

        # Build table data
        table_data = [header]

        # Group exams by subject
        subjects = {}
        for exam in exams:
            if exam.subject.name not in subjects:
                subjects[exam.subject.name] = []
            subjects[exam.subject.name].append(exam)

        # Add rows for each subject
        for subject_name, subject_exams in subjects.items():
            row = [subject_name]
            total_obtained = Decimal('0.00')
            total_max = Decimal('0.00')
            grades_list = []

            for exam_type in exam_types:
                # Find exam for this subject and exam type
                exam = next((e for e in subject_exams if e.exam_type == exam_type), None)

                if exam:
                    try:
                        mark = StudentMark.objects.get(exam=exam, student=self.student)
                        if mark.is_absent:
                            row.append("Absent")
                        else:
                            row.append(f"{mark.marks_obtained}/{exam.max_marks}")
                            total_obtained += mark.marks_obtained or Decimal('0.00')
                            total_max += exam.max_marks

                            if per_type_pct:
                                row.append(f"{mark.percentage:.1f}" if mark.percentage else "-")
                            if per_type_grade:
                                row.append(mark.grade or "-")
                                if mark.grade:
                                    grades_list.append(mark.grade)
                    except StudentMark.DoesNotExist:
                        row.append("-")
                        if per_type_pct:
                            row.append("-")
                        if per_type_grade:
                            row.append("-")
                else:
                    row.append("-")
                    if per_type_pct:
                        row.append("-")
                    if per_type_grade:
                        row.append("-")

            # Add total percentage
            if show_percentages:
                if total_max > 0:
                    total_percentage = (total_obtained / total_max) * 100
                    row.append(f"{total_percentage:.1f}")
                else:
                    row.append("-")

            # Overall grade of the subject across the exam types, from the school's own grading scale
            if show_grades:
                if total_max > 0:
                    row.append(grade_lookup.grade(total_obtained / total_max * 100) or "-")
                else:
                    row.append("-")

            # Add rank (if available)
            if self.template.show_ranks:
                row.append("-")  # Rank would need to be calculated separately

            table_data.append(row)

        # Create table
        table = Table(table_data, repeatRows=1)

        # Style the table
        style = [
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('TEXTCOLOR', (0, 0), (-1, 0), self.theme.foreground),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(self.theme_color)),
            ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, self._stripe]),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]

        table.setStyle(TableStyle(style))
        elements.append(table)

        return elements

    def _build_attendance_section(self):
        """Build attendance section."""
        elements = []

        elements.append(Paragraph("ATTENDANCE", self.styles['SectionHeader']))

        data = [
            ['Total Days', 'Days Present', 'Days Absent', 'Attendance %'],
            [
                str(self.report_card.total_days or 0),
                str(self.report_card.days_present or 0),
                str((self.report_card.total_days or 0) - (self.report_card.days_present or 0)),
                f"{self.report_card.attendance_percentage or 0:.2f}%"
            ]
        ]

        table = Table(data, colWidths=[1.75*inch, 1.75*inch, 1.75*inch, 1.75*inch])
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TEXTCOLOR', (0, 0), (-1, 0), self.theme.foreground),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(self.theme_color)),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))

        elements.append(table)
        return elements

    def _build_summary(self):
        """Build performance summary section."""
        elements = []

        elements.append(Paragraph("PERFORMANCE SUMMARY", self.styles['SectionHeader']))

        data = [
            ['Total Marks Obtained', 'Maximum Marks', 'Percentage', 'Overall Grade', 'Class Rank'],
            [
                f"{self.report_card.total_marks or 0:.2f}",
                f"{self.report_card.max_marks or 0:.2f}",
                f"{self.report_card.percentage or 0:.2f}%",
                self.report_card.overall_grade or '-',
                str(self.report_card.class_rank) if self.report_card.class_rank else '-'
            ]
        ]

        table = Table(data, colWidths=[1.4*inch, 1.4*inch, 1.4*inch, 1.4*inch, 1.4*inch])
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TEXTCOLOR', (0, 0), (-1, 0), self.theme.foreground),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(self.theme_color)),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))

        elements.append(table)
        return elements

    def _build_remarks(self):
        """Build remarks section."""
        elements = []

        if self.template.show_class_teacher_comments and self.report_card.class_teacher_remarks:
            elements.append(Paragraph("CLASS TEACHER'S REMARKS", self.styles['SectionHeader']))
            elements.append(Paragraph(safe_para(self.report_card.class_teacher_remarks), self.styles['Remarks']))
            elements.append(Spacer(1, 0.1*inch))

        if self.report_card.principal_remarks:
            elements.append(Paragraph("PRINCIPAL'S REMARKS", self.styles['SectionHeader']))
            elements.append(Paragraph(safe_para(self.report_card.principal_remarks), self.styles['Remarks']))

        return elements

    def _build_signatures(self):
        """Build signature section."""
        elements = []

        # Principal: the school's signing authority for report cards; else the template's own
        # signature image (legacy); else a blank line.
        principal_cell = '_________________'
        principal_label = 'Principal'
        parts = authority_parts(getattr(self.student, 'organization', None), 'report_card', 2.1*inch)
        if parts is not None:
            principal_cell, principal_label = parts
        elif self.template.show_principal_signature and self.template.principal_signature:
            try:
                sig_image = Image(
                    self.template.principal_signature.path,
                    width=1.5*inch, height=0.5*inch
                )
                sig_image.hAlign = 'CENTER'
                principal_cell = sig_image
            except Exception:
                pass

        # Create signature table
        data = [
            ['_________________', '_________________', principal_cell],
            ['Class Teacher', 'Parent/Guardian', principal_label]
        ]

        table = Table(data, colWidths=[2.3*inch, 2.3*inch, 2.3*inch])
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('VALIGN', (0, 0), (-1, 0), 'BOTTOM'),
            ('TOPPADDING', (0, 0), (-1, 0), 20),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 6),
        ]))

        elements.append(KeepTogether([Spacer(1, 0.3*inch), table]))

        return elements

    def _generate_filename(self):
        """Generate filename for the PDF."""
        return f"report_card_{self.student.admission_number}_{self.academic_year.name}_{self.report_card.term}.pdf".replace(
            ' ', '_'
        ).replace('/', '_')


def generate_combined_pdf(report_cards, template=None, board=None, language=None):
    """
    Combine multiple students' report cards into ONE PDF, one student per
    page (via PageBreak), using a single SimpleDocTemplate.build() call.

    This avoids needing a PDF-merge dependency (e.g. pypdf) for bulk
    generation - every student's flowables are built into one shared story.

    Args:
        report_cards: non-empty iterable of ReportCard instances
        template: optional ReportCardTemplate override applied to all cards

    Returns:
        bytes: the combined PDF content
    """
    report_cards = list(report_cards)
    if not report_cards:
        raise ValueError("No report cards provided")

    first_generator = ReportCardPDFGenerator(report_cards[0], template, board, language)

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=first_generator.page_size,
        rightMargin=0.75*inch,
        leftMargin=0.75*inch,
        topMargin=0.75*inch,
        bottomMargin=0.75*inch,
        title="Report Cards"
    )

    story = []
    for index, report_card in enumerate(report_cards):
        generator = first_generator if index == 0 else ReportCardPDFGenerator(report_card, template, board, language)
        story.extend(generator.build_story())
        if index < len(report_cards) - 1:
            story.append(PageBreak())

    doc.build(story)
    pdf_content = buffer.getvalue()
    buffer.close()
    return pdf_content
