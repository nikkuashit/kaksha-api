"""
Board-specific report card layouts (CBSE / ICSE / State) with an optional
English + Hindi bilingual mode.

Called from ReportCardPDFGenerator.build_story() whenever the school's
``report_card_board`` is not ``generic`` or the language is ``en_hi``. The
legacy layout stays in reports/pdf_generator.py for generic + English.

Assumptions (documented, not official board rules): grade bands below are the
commonly printed CBSE 9-point scale and a simple ICSE-style percentage scale;
schools needing other bands can still override the grade on each StudentMark.
"""
from collections import OrderedDict
from decimal import Decimal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Image, KeepTogether, Paragraph, Spacer, Table, TableStyle

from kaksha.branding_assets import authority_parts, get_logo_image

from .fonts import get_devanagari_font

BOARDS = ('generic', 'cbse', 'icse', 'state')
LANGUAGES = ('en', 'en_hi')

# key -> (English, Hindi)
LABELS = {
    'report_card': ('REPORT CARD', 'प्रगति पत्रक'),
    'academic_year': ('Academic Year', 'शैक्षणिक सत्र'),
    'student_name': ('Student Name', 'छात्र का नाम'),
    'admission_no': ('Admission No', 'प्रवेश संख्या'),
    'class_section': ('Class / Section', 'कक्षा / अनुभाग'),
    'roll_no': ('Roll No', 'अनुक्रमांक'),
    'dob': ('Date of Birth', 'जन्म तिथि'),
    'father': ("Father's Name", 'पिता का नाम'),
    'mother': ("Mother's Name", 'माता का नाम'),
    'scholastic': ('Scholastic Areas', 'शैक्षणिक क्षेत्र'),
    'co_scholastic': ('Co-Scholastic Areas', 'सह-शैक्षणिक क्षेत्र'),
    'subject': ('Subject', 'विषय'),
    'marks': ('Marks', 'अंक'),
    'max_marks': ('Max Marks', 'पूर्णांक'),
    'obtained': ('Marks Obtained', 'प्राप्तांक'),
    'percent': ('Percentage', 'प्रतिशत'),
    'grade': ('Grade', 'श्रेणी'),
    'total': ('Total', 'योग'),
    'area': ('Area', 'क्षेत्र'),
    'attendance': ('Attendance', 'उपस्थिति'),
    'working_days': ('Working Days', 'कार्य दिवस'),
    'days_present': ('Days Present', 'उपस्थित दिन'),
    'attendance_pct': ('Attendance %', 'उपस्थिति %'),
    'result': ('Result', 'परिणाम'),
    'overall': ('Overall', 'कुल'),
    'rank': ('Rank', 'स्थान'),
    'remarks': ('Remarks', 'टिप्पणी'),
    'teacher_remarks': ("Class Teacher's Remarks", 'कक्षा अध्यापक की टिप्पणी'),
    'principal_remarks': ("Principal's Remarks", 'प्रधानाचार्य की टिप्पणी'),
    'class_teacher': ('Class Teacher', 'कक्षा अध्यापक'),
    'parent': ('Parent / Guardian', 'अभिभावक'),
    'principal': ('Principal', 'प्रधानाचार्य'),
    'absent': ('Absent', 'अनुपस्थित'),
    'grade_scale': ('Grading scale', 'श्रेणी मापदंड'),
}

BOARD_TITLES = {
    'cbse': 'CBSE',
    'icse': 'ICSE',
    'state': 'State Board',
    'generic': '',
}

CBSE_BANDS = [(91, 'A1'), (81, 'A2'), (71, 'B1'), (61, 'B2'), (51, 'C1'), (41, 'C2'), (33, 'D'), (0, 'E')]
ICSE_BANDS = [(90, 'A+'), (80, 'A'), (70, 'B+'), (60, 'B'), (50, 'C'), (40, 'D'), (0, 'E')]
STATE_BANDS = [(75, 'A'), (60, 'B'), (45, 'C'), (33, 'D'), (0, 'E')]

DEFAULT_CO_SCHOLASTIC_AREAS = ['Work Education', 'Art Education', 'Health & Physical Education', 'Discipline']


def grade_for_percentage(board, pct):
    bands = {'cbse': CBSE_BANDS, 'icse': ICSE_BANDS}.get(board, STATE_BANDS)
    for floor, grade in bands:
        if pct >= floor:
            return grade
    return bands[-1][1]


def _scale_text(board):
    bands = {'cbse': CBSE_BANDS, 'icse': ICSE_BANDS}.get(board, STATE_BANDS)
    top = 100
    parts = []
    for floor, grade in bands:
        parts.append(f'{grade}: {floor}-{top}')
        top = floor - 1
    return ', '.join(parts)


class _Ctx:
    """Label rendering + styles for one report card."""

    def __init__(self, gen):
        self.gen = gen
        self.board = gen.board
        self.font = get_devanagari_font() if gen.language == 'en_hi' else None
        self.theme = colors.HexColor(gen.theme_color)
        self.stripe = gen.theme.tint if gen.theme.custom else colors.HexColor('#f7fafc')
        self.total_bg = gen.theme.tint if gen.theme.custom else colors.HexColor('#edf2f7')
        self.cell = ParagraphStyle('bcCell', fontName='Helvetica', fontSize=8, leading=10)
        self.cell_c = ParagraphStyle('bcCellC', parent=self.cell, alignment=TA_CENTER)
        self.head = ParagraphStyle('bcHead', parent=self.cell_c, fontName='Helvetica-Bold',
                          textColor=gen.theme.foreground)
        self.bold = ParagraphStyle('bcBold', parent=self.cell, fontName='Helvetica-Bold')

    @property
    def bilingual(self):
        return self.font is not None

    def label(self, key):
        en, hi = LABELS[key]
        if self.font:
            return f'{escape(en)} / <font name="{self.font}">{escape(hi)}</font>'
        return escape(en)

    def p(self, text, style=None):
        return Paragraph(text, style or self.cell)

    def lab(self, key, style=None):
        return Paragraph(self.label(key), style or self.bold)

    def head_cell(self, key):
        return Paragraph(self.label(key), self.head)

    def section_header(self, key):
        return Paragraph(self.label(key), self.gen.styles['SectionHeader'])


def _style(ctx, header=True):
    base = [
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]
    if header:
        base += [('BACKGROUND', (0, 0), (-1, 0), ctx.theme)]
    return base


def _fmt(d):
    d = Decimal(d)
    return f'{d.normalize():f}' if d == d.to_integral() else f'{d:.1f}'


def _parent_names(student):
    father = mother = ''
    try:
        from academics.models import StudentParent
        links = StudentParent.objects.filter(student=student).select_related('parent')
        for link in links:
            name = f'{link.parent.first_name} {link.parent.last_name}'.strip()
            if link.parent.relation == 'father' and not father:
                father = name
            elif link.parent.relation == 'mother' and not mother:
                mother = name
    except Exception:
        pass
    return father, mother


def collect_marks(gen):
    """-> (exam_types, OrderedDict subject -> {exam_type_id: cell}) with cell = dict(obt, max, absent, grade)."""
    from academics.models import Exam, StudentMark
    rc = gen.report_card
    exam_types = list(rc.exam_types.all().order_by('name'))
    from .exam_scope import exams_for_section
    exams = exams_for_section(gen.academic_year, exam_types, gen.section).select_related('subject', 'exam_type').order_by('subject__name')
    marks = {m.exam_id: m for m in StudentMark.objects.filter(student=gen.student, exam__in=exams)}
    subjects = OrderedDict()
    for exam in exams:
        mark = marks.get(exam.id)
        cell = None
        if mark is not None:
            if mark.is_absent:
                cell = {'absent': True, 'obt': None, 'max': exam.max_marks, 'grade': ''}
            elif mark.marks_obtained is not None:
                cell = {'absent': False, 'obt': mark.marks_obtained, 'max': exam.max_marks, 'grade': mark.grade or ''}
        subjects.setdefault(exam.subject.name, {})[exam.exam_type_id] = cell
    return exam_types, subjects


def _totals(cells):
    obt = sum((c['obt'] for c in cells if c and c['obt'] is not None), Decimal('0'))
    mx = sum((c['max'] for c in cells if c and c['obt'] is not None), Decimal('0'))
    pct = (obt / mx * 100) if mx else None
    return obt, mx, pct


def _header_block(ctx):
    from tenants.branding import get_school_name
    gen = ctx.gen
    org = getattr(gen.student, 'organization', None)
    out = []
    if gen.template.show_school_logo:
        logo = get_logo_image(org, 0.8 * inch, 0.8 * inch)
        if logo is not None:
            logo.hAlign = 'CENTER'
            out.append(logo)
    out.append(Paragraph(escape(get_school_name(org)), gen.styles['SchoolName']))
    board = BOARD_TITLES.get(ctx.board, '')
    title = ctx.label('report_card')
    if board:
        title = f'{escape(board)} {title}'
    out.append(Paragraph(title, gen.styles['ReportCardTitle']))
    out.append(Paragraph(
        f'{ctx.label("academic_year")}: {escape(gen.academic_year.name)} | {escape(gen.report_card.term)}',
        gen.styles['StudentInfo']))
    if gen.theme.custom:
        from reportlab.platypus import HRFlowable
        out.append(HRFlowable(width='100%', thickness=2, color=gen.theme.primary, spaceBefore=4, spaceAfter=4))
    return out


def _student_block(ctx):
    gen = ctx.gen
    st = gen.student
    father, mother = _parent_names(st)
    L, V = ctx.lab, lambda t: ctx.p(escape(str(t or '-')))
    rows = [
        [L('student_name'), V(st.full_name), L('admission_no'), V(st.admission_number)],
        [L('class_section'), V(gen.section.full_name if gen.section else ''), L('roll_no'), V(st.roll_number)],
        [L('dob'), V(st.date_of_birth.strftime('%d-%m-%Y')), L('father'), V(father)],
        [L('mother'), V(mother), '', ''],
    ]
    t = Table(rows, colWidths=[1.4 * inch, 2.0 * inch, 1.4 * inch, 2.0 * inch])
    t.setStyle(TableStyle(_style(ctx, header=False) + [('SPAN', (1, 3), (3, 3))]))
    return [t]


def _scholastic_table(ctx, exam_types, subjects):
    gen = ctx.gen
    board = ctx.board
    show_pct = gen.template.show_percentages
    combined = board == 'icse'
    out = [ctx.section_header('scholastic'), Spacer(1, 0.05 * inch)]
    if combined:
        header = [ctx.head_cell('subject'), ctx.head_cell('max_marks'), ctx.head_cell('obtained'),
                  ctx.head_cell('percent'), ctx.head_cell('grade')]
    else:
        header = [ctx.head_cell('subject')]
        for et in exam_types:
            header.append(Paragraph(f'{escape(et.name)}<br/>{ctx.label("marks")}', ctx.head))
        header += [ctx.head_cell('total')]
        if show_pct:
            header.append(ctx.head_cell('percent'))
        header.append(ctx.head_cell('grade'))
    rows = [header]
    grand_obt = grand_max = Decimal('0')
    for subject, by_type in subjects.items():
        cells = list(by_type.values())
        obt, mx, pct = _totals(cells)
        grand_obt += obt
        grand_max += mx
        grade = grade_for_percentage(board, pct) if pct is not None else '-'
        pct_txt = f'{pct:.1f}' if pct is not None else '-'
        row = [ctx.p(escape(subject))]
        if combined:
            row += [ctx.p(_fmt(mx) if mx else '-', ctx.cell_c), ctx.p(_fmt(obt) if mx else '-', ctx.cell_c),
                    ctx.p(pct_txt, ctx.cell_c), ctx.p(grade, ctx.cell_c)]
        else:
            for et in exam_types:
                c = by_type.get(et.id)
                if c is None:
                    txt = '-'
                elif c['absent']:
                    txt = 'AB'
                else:
                    txt = f"{_fmt(c['obt'])}/{_fmt(c['max'])}"
                row.append(ctx.p(txt, ctx.cell_c))
            row.append(ctx.p(f'{_fmt(obt)}/{_fmt(mx)}' if mx else '-', ctx.cell_c))
            if show_pct:
                row.append(ctx.p(pct_txt, ctx.cell_c))
            row.append(ctx.p(grade, ctx.cell_c))
        rows.append(row)
    if not subjects:
        rows.append([ctx.p('-')] + [ctx.p('-', ctx.cell_c)] * (len(header) - 1))
    # Grand total row
    g_pct = (grand_obt / grand_max * 100) if grand_max else None
    g_grade = grade_for_percentage(board, g_pct) if g_pct is not None else '-'
    if combined:
        rows.append([ctx.lab('total'), ctx.p(_fmt(grand_max), ctx.bold), ctx.p(_fmt(grand_obt), ctx.bold),
                     ctx.p(f'{g_pct:.1f}' if g_pct is not None else '-', ctx.bold), ctx.p(g_grade, ctx.bold)])
    else:
        tail = [ctx.lab('total')] + [''] * len(exam_types) + [ctx.p(f'{_fmt(grand_obt)}/{_fmt(grand_max)}', ctx.bold)]
        if show_pct:
            tail.append(ctx.p(f'{g_pct:.1f}' if g_pct is not None else '-', ctx.bold))
        tail.append(ctx.p(g_grade, ctx.bold))
        rows.append(tail)
    t = Table(rows, repeatRows=1)
    t.setStyle(TableStyle(_style(ctx) + [
        ('BACKGROUND', (0, -1), (-1, -1), ctx.total_bg),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, ctx.stripe]),
    ]))
    out.append(t)
    out.append(Spacer(1, 0.04 * inch))
    scale = f'{ctx.label("grade_scale")}: {escape(_scale_text(board))}'
    out.append(Paragraph(scale, ParagraphStyle('bcScale', parent=ctx.cell, fontSize=7, textColor=colors.grey)))
    return out, g_pct, g_grade


def _co_scholastic_block(ctx):
    from .models import ReportCard  # noqa: F401  (keeps import graph lazy)
    from compliance.models import CoScholasticGrade
    gen = ctx.gen
    entries = list(CoScholasticGrade.all_objects.filter(
        student=gen.student, academic_year=gen.academic_year, term=gen.report_card.term).order_by('area'))
    out = [ctx.section_header('co_scholastic'), Spacer(1, 0.05 * inch)]
    rows = [[ctx.head_cell('area'), ctx.head_cell('grade'), ctx.head_cell('remarks')]]
    if entries:
        for e in entries:
            rows.append([ctx.p(escape(e.area)), ctx.p(e.grade, ctx.cell_c), ctx.p(escape(e.remarks))])
    else:
        for area in DEFAULT_CO_SCHOLASTIC_AREAS:
            rows.append([ctx.p(escape(area)), ctx.p('-', ctx.cell_c), ctx.p('')])
    t = Table(rows, colWidths=[2.8 * inch, 0.9 * inch, 3.1 * inch], repeatRows=1)
    t.setStyle(TableStyle(_style(ctx)))
    out.append(t)
    out.append(Spacer(1, 0.04 * inch))
    out.append(Paragraph('A: Outstanding, B: Very Good, C: Good, D: Satisfactory, E: Needs Improvement',
                         ParagraphStyle('bcScale2', parent=ctx.cell, fontSize=7, textColor=colors.grey)))
    return out


def _attendance_block(ctx):
    rc = ctx.gen.report_card
    rows = [
        [ctx.head_cell('working_days'), ctx.head_cell('days_present'), ctx.head_cell('attendance_pct')],
        [ctx.p(str(rc.total_days if rc.total_days is not None else '-'), ctx.cell_c),
         ctx.p(str(rc.days_present if rc.days_present is not None else '-'), ctx.cell_c),
         ctx.p(f'{rc.attendance_percentage:.1f}%' if rc.attendance_percentage is not None else '-', ctx.cell_c)],
    ]
    t = Table(rows, colWidths=[2.2 * inch] * 3)
    t.setStyle(TableStyle(_style(ctx)))
    return [ctx.section_header('attendance'), Spacer(1, 0.05 * inch), t]


def _result_block(ctx, pct, grade):
    rc = ctx.gen.report_card
    rank = rc.class_rank if (ctx.gen.template.show_ranks and rc.class_rank) else '-'
    rows = [
        [ctx.head_cell('overall'), ctx.head_cell('percent'), ctx.head_cell('grade'), ctx.head_cell('rank')],
        [ctx.p('', ctx.cell_c), ctx.p(f'{pct:.1f}%' if pct is not None else '-', ctx.cell_c),
         ctx.p(grade or '-', ctx.cell_c), ctx.p(str(rank), ctx.cell_c)],
    ]
    rows[1][0] = ctx.lab('result', ctx.bold)
    t = Table(rows, colWidths=[1.7 * inch] * 4)
    t.setStyle(TableStyle(_style(ctx)))
    return [t]


def _remarks_block(ctx):
    rc = ctx.gen.report_card
    out = []
    if rc.class_teacher_remarks:
        out += [ctx.section_header('teacher_remarks'), Paragraph(escape(rc.class_teacher_remarks), ctx.gen.styles['Remarks'])]
    if rc.principal_remarks:
        out += [ctx.section_header('principal_remarks'), Paragraph(escape(rc.principal_remarks), ctx.gen.styles['Remarks'])]
    return out


def _signatures(ctx):
    org = getattr(ctx.gen.student, 'organization', None)
    parts = authority_parts(org, 'report_card', 2.1 * inch)
    principal_top, principal_label = parts if parts is not None else ('_________________', ctx.lab('principal', ctx.cell_c))
    rows = [['_________________', '_________________', principal_top],
            [ctx.lab('class_teacher', ctx.cell_c), ctx.lab('parent', ctx.cell_c), principal_label]]
    t = Table(rows, colWidths=[2.3 * inch] * 3)
    t.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, 0), 'BOTTOM'),
                           ('TOPPADDING', (0, 0), (-1, 0), 20)]))
    return [KeepTogether([Spacer(1, 0.3 * inch), t])]


def build_board_story(gen):
    """Flowables for one student's report card in the board/language selected on ``gen``."""
    ctx = _Ctx(gen)
    exam_types, subjects = collect_marks(gen)
    story = []
    story += _header_block(ctx)
    story.append(Spacer(1, 0.12 * inch))
    story += _student_block(ctx)
    story.append(Spacer(1, 0.15 * inch))
    table, pct, grade = _scholastic_table(ctx, exam_types, subjects)
    story += table
    story.append(Spacer(1, 0.15 * inch))
    if ctx.board == 'cbse':
        story += _co_scholastic_block(ctx)
        story.append(Spacer(1, 0.15 * inch))
    if gen.template.show_attendance:
        story += _attendance_block(ctx)
        story.append(Spacer(1, 0.15 * inch))
    story += _result_block(ctx, pct, grade)
    story.append(Spacer(1, 0.12 * inch))
    if gen.template.show_remarks or gen.template.show_class_teacher_comments:
        story += _remarks_block(ctx)
    story += _signatures(ctx)
    return story
