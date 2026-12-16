"""توليد مستندات PDF عربية موحّدة الشكل بدل الطباعة من المتصفح."""

from __future__ import annotations

import io
import re
from urllib.parse import quote

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image
from django.conf import settings
from django.http import HttpResponse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT_REGULAR = 'Cairo'
FONT_BOLD = 'Cairo-Bold'
FONT_DIR = settings.BASE_DIR / 'static' / 'fonts'

PAGE_WIDTH = A4[0]
MARGIN_X = 12 * mm
MARGIN_TOP = 31 * mm
MARGIN_BOTTOM = 16 * mm
CONTENT_WIDTH = PAGE_WIDTH - (2 * MARGIN_X)
META_LABEL_WIDTH = 42 * mm
LETTERHEAD_PATH = settings.BASE_DIR / 'static' / 'letterhead.jpg'

BRAND = colors.HexColor('#05895A')
DARK = colors.HexColor('#04603F')
ACCENT = colors.HexColor('#C9A739')
INK = colors.HexColor('#1B2A24')
MUTED = colors.HexColor('#5F6F68')
BORDER = colors.HexColor('#CFDED7')
STRIPE = colors.HexColor('#F4FAF7')
HEAD_BG = colors.HexColor('#EAF4EF')

# بعض الخطوط لا تضم صور الحروف المنفصلة من نطاق العربية التقديمية، فتُستبدل بأحرفها الأساسية
# التي ترسم بالشكل نفسه. الصور المتصلة والنهائية والابتدائية والوسطية موجودة كاملة.
ISOLATED_FORMS = {
    0xFE80: '\u0621', 0xFE81: '\u0622', 0xFE83: '\u0623', 0xFE85: '\u0624',
    0xFE87: '\u0625', 0xFE89: '\u0626', 0xFE8D: '\u0627', 0xFE8F: '\u0628',
    0xFE93: '\u0629', 0xFE95: '\u062A', 0xFE99: '\u062B', 0xFE9D: '\u062C',
    0xFEA1: '\u062D', 0xFEA5: '\u062E', 0xFEA9: '\u062F', 0xFEAB: '\u0630',
    0xFEAD: '\u0631', 0xFEAF: '\u0632', 0xFEB1: '\u0633', 0xFEB5: '\u0634',
    0xFEB9: '\u0635', 0xFEBD: '\u0636', 0xFEC1: '\u0637', 0xFEC5: '\u0638',
    0xFEC9: '\u0639', 0xFECD: '\u063A', 0xFED1: '\u0641', 0xFED5: '\u0642',
    0xFED9: '\u0643', 0xFEDD: '\u0644', 0xFEE1: '\u0645', 0xFEE5: '\u0646',
    0xFEE9: '\u0647', 0xFEED: '\u0648', 0xFEEF: '\u0649', 0xFEF1: '\u064A',
}


def _register_font(name: str, filename: str) -> None:
    if name in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / filename)))


_register_font(FONT_REGULAR, 'Cairo-Regular.ttf')
_register_font(FONT_BOLD, 'Cairo-Bold.ttf')

REPORT_META_LEFT = ParagraphStyle(
    'PdfReportMetaLeft', fontName=FONT_BOLD, fontSize=9.5, leading=14,
    alignment=TA_LEFT, textColor=DARK,
)
REPORT_META_RIGHT = ParagraphStyle(
    'PdfReportMetaRight', fontName=FONT_REGULAR, fontSize=9.5, leading=14,
    alignment=TA_RIGHT, textColor=MUTED,
)
EMPTY_NOTE = ParagraphStyle(
    'PdfEmptyNote', fontName=FONT_REGULAR, fontSize=11, leading=18,
    alignment=TA_CENTER, textColor=MUTED, spaceBefore=30 * mm,
)
HEADING = ParagraphStyle(
    'PdfHeading', fontName=FONT_BOLD, fontSize=12.5, leading=18,
    alignment=TA_RIGHT, textColor=BRAND, spaceBefore=5 * mm, spaceAfter=2.5 * mm,
)
BODY = ParagraphStyle(
    'PdfBody', fontName=FONT_REGULAR, fontSize=10.5, leading=18,
    alignment=TA_RIGHT, textColor=INK,
)
META_LABEL = ParagraphStyle(
    'PdfMetaLabel', fontName=FONT_BOLD, fontSize=9, leading=14,
    alignment=TA_RIGHT, textColor=MUTED,
)
META_VALUE = ParagraphStyle(
    'PdfMetaValue', fontName=FONT_REGULAR, fontSize=10, leading=15,
    alignment=TA_RIGHT, textColor=INK,
)
CELL = ParagraphStyle(
    'PdfCell', fontName=FONT_REGULAR, fontSize=9.2, leading=13.5,
    alignment=TA_RIGHT, textColor=INK,
)
CELL_HEAD = ParagraphStyle(
    'PdfCellHead', fontName=FONT_BOLD, fontSize=9.2, leading=13.5,
    alignment=TA_RIGHT, textColor=colors.white,
)
CELL_FOOTER = ParagraphStyle(
    'PdfCellFooter', fontName=FONT_BOLD, fontSize=9.5, leading=14,
    alignment=TA_LEFT, textColor=DARK,
)


def ar(text) -> str:
    """يعيد تشكيل النص العربي بترتيب العرض الصحيح لـ ReportLab."""
    value = '' if text is None else str(text)
    if not value.strip():
        return value
    return get_display(arabic_reshaper.reshape(value)).translate(ISOLATED_FORMS)


def pdf_date(value) -> str:
    return value.strftime('%d/%m/%Y') if value else '—'


def pdf_time(value) -> str:
    return value.strftime('%H:%M') if value else '—'


def pdf_datetime(value) -> str:
    if not value:
        return '—'
    return timezone.localtime(value).strftime('%d/%m/%Y %H:%M')


def _wrap_line(line: str, width: float, style: ParagraphStyle) -> list[str]:
    """يقسم سطرًا منطقيًا إلى أجزاء تناسب العرض قبل التشكيل البصري.

    النص بعد ``ar()`` يصبح بترتيب بصري (LTR)؛ لو تركناه لـ ReportLab يلتفّه
    فإن الأسطر الملتفّة تظهر بترتيب معكوس (الجزء الأخير فوق). لذلك
    نلتفّ هنا على حدود الكلمات ونشكّل كل جزء على حدة.
    """
    chunks: list[str] = []
    current = ''
    for word in line.split(' '):
        candidate = f'{current} {word}'.strip()
        if current and pdfmetrics.stringWidth(ar(candidate), style.fontName, style.fontSize) > width:
            chunks.append(current)
            current = word
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or ['']


def _rich(text, style: ParagraphStyle, width: float | None = None) -> Paragraph:
    lines = str(text if text is not None else '').replace('\r\n', '\n').split('\n')
    parts = []
    for line in lines:
        parts.extend(_wrap_line(line, width, style) if width else [line])
    safe = '<br/>'.join(_escape(line) for line in parts) or '&#160;'
    return Paragraph(safe, style)


def _escape(text: str) -> str:
    return ar(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _meta_block(meta: list[tuple[str, str]], content_width: float = CONTENT_WIDTH) -> Table:
    rows = [[_rich(value, META_VALUE), _rich(label, META_LABEL)] for label, value in meta]
    table = Table(
        rows,
        colWidths=[content_width - META_LABEL_WIDTH, META_LABEL_WIDTH],
        hAlign='RIGHT',
    )
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), STRIPE),
        ('BOX', (0, 0), (-1, -1), 0.5, BORDER),
        ('INNERGRID', (0, 0), (-1, -1), 0.4, BORDER),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    return table


def _column_widths(headers: list[str], rows: list[list], content_width: float) -> list[float]:
    """عرض كل عمود بنسبة أطول محتوى فيه — الأعمدة النصية تأخذ مساحة أكبر."""
    weights = []
    for i, label in enumerate(headers):
        widest = pdfmetrics.stringWidth(ar(str(label)), FONT_BOLD, CELL_HEAD.fontSize)
        for row in rows:
            if i < len(row):
                for line in str(row[i]).split('\n'):
                    widest = max(widest, pdfmetrics.stringWidth(
                        ar(line), FONT_REGULAR, CELL.fontSize))
        weights.append(min(max(widest + 16, 30), 170))
    total = sum(weights) or 1
    return [content_width * w / total for w in weights]


def _data_table(headers: list[str], rows: list[list], content_width: float = CONTENT_WIDTH,
                footer: str = '') -> Table:
    columns = len(headers)
    logical_widths = _column_widths(headers, rows, content_width)

    def cell_paragraph(value, style, col_index):
        return _rich(value, style, max(logical_widths[col_index] - 14, 20))

    body = [
        [cell_paragraph(cell, CELL, columns - 1 - j) for j, cell in enumerate(reversed(row))]
        for row in rows
    ]
    head = [
        cell_paragraph(label, CELL_HEAD, columns - 1 - j)
        for j, label in enumerate(reversed(headers))
    ]
    data = [head, *body]
    if footer:
        data.append([_rich(footer, CELL_FOOTER, content_width - 14)] + [''] * (columns - 1))
    table = Table(data, colWidths=list(reversed(logical_widths)), repeatRows=1, hAlign='RIGHT')
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), BRAND),
        ('GRID', (0, 0), (-1, -1), 0.4, BORDER),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]
    for index in range(1, len(body) + 1):
        if index % 2 == 0:
            style.append(('BACKGROUND', (0, index), (-1, index), STRIPE))
    if footer:
        style += [
            ('SPAN', (0, -1), (-1, -1)),
            ('BACKGROUND', (0, -1), (-1, -1), HEAD_BG),
            ('ALIGN', (0, -1), (-1, -1), 'LEFT'),
        ]
    table.setStyle(TableStyle(style))
    return table


_letterhead_image = None


def _letterhead():
    """صورة الترويسة (شعار الهوية) تُحمَّل مرة واحدة وتُخزَّن مؤقتًا."""
    global _letterhead_image
    if _letterhead_image is None and LETTERHEAD_PATH.exists():
        try:
            _letterhead_image = ImageReader(str(LETTERHEAD_PATH))
        except Exception:
            _letterhead_image = False
    return _letterhead_image or None


_dove_cache = None


def _dove_variants():
    """نسخ من الحمامة بدرجات البروز الثلاث (ظل/أصل/إبراز) — تُجهَّز مرة واحدة.

    تُستخرج كـ silhouette نظيفة من الترويسة: عتبة رمادية + تنعيم + إزالة
    النقاط ثم قصّ المحيط الفعلي — فتظهر كأنها محفورة في الورق لا مطبوعة.
    """
    global _dove_cache
    if _dove_cache is None:
        try:
            from PIL import ImageFilter
            mark = Image.open(LETTERHEAD_PATH).convert('L').crop((4, 0, 198, 151))
            mask = mark.filter(ImageFilter.GaussianBlur(0.8)).point(lambda v: 255 if v < 185 else 0)
            mask = mask.filter(ImageFilter.MedianFilter(3))
            bbox = mask.getbbox()
            if not bbox:
                raise ValueError('empty dove')
            mask = mask.crop(bbox)
            variants = []
            for hexcolor in ('#D5CDBB', '#FFFFFF', '#E7E0CE'):
                col = colors.HexColor(hexcolor)
                tone = Image.new('RGBA', mask.size,
                                 tuple(int(round(v * 255)) for v in (col.red, col.green, col.blue)) + (255,))
                tone.putalpha(mask)
                variants.append((ImageReader(tone), *tone.size))
            _dove_cache = variants
        except Exception:
            _dove_cache = False
    return _dove_cache or None


def draw_page_header(canvas, page_width: float, page_height: float) -> None:
    """ترويسة هوية البريد — تُرسم في كل صفحة مثل تقارير الدوت نت."""
    canvas.setFont(FONT_BOLD, 15)
    canvas.setFillColor(DARK)
    canvas.drawRightString(page_width - MARGIN_X, page_height - 15 * mm, ar('البريد المصري'))
    canvas.setFont(FONT_BOLD, 10.5)
    canvas.setFillColor(MUTED)
    canvas.drawRightString(
        page_width - MARGIN_X, page_height - 20.5 * mm,
        ar('مساعد رئيس مجلس الإدارة للموارد البشرية'),
    )
    image = _letterhead()
    if image is not None:
        width, height = 176, 176 * 155 / 567
        canvas.drawImage(
            image, MARGIN_X, page_height - 10 * mm - height,
            width=width, height=height, mask='auto', preserveAspectRatio=True,
        )
    rule_y = page_height - 29 * mm
    canvas.setStrokeColor(DARK)
    canvas.setLineWidth(2.4)
    canvas.line(MARGIN_X, rule_y, page_width - MARGIN_X, rule_y)
    canvas.setStrokeColor(ACCENT)
    canvas.line(MARGIN_X, rule_y, MARGIN_X + 76, rule_y)


def _page_footer(canvas, page_width: float, note: str) -> None:
    canvas.setStrokeColor(BORDER)
    canvas.setLineWidth(0.8)
    canvas.line(MARGIN_X, MARGIN_BOTTOM - 4 * mm, page_width - MARGIN_X, MARGIN_BOTTOM - 4 * mm)
    canvas.setFont(FONT_BOLD, 8.5)
    canvas.setFillColor(DARK)
    canvas.drawRightString(
        page_width - MARGIN_X, MARGIN_BOTTOM - 9 * mm,
        ar('الإدارة العامة لدعم الموارد البشرية'),
    )
    canvas.setFont(FONT_REGULAR, 8)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN_X, MARGIN_BOTTOM - 9 * mm, ar(note))


def _decorator(page_size, footer_note: str):
    def _decorate(canvas, doc) -> None:
        canvas.saveState()
        draw_page_header(canvas, page_size[0], page_size[1])
        _page_footer(canvas, page_size[0], footer_note)
        canvas.restoreState()
    return _decorate


class NumberedCanvas(pdfcanvas.Canvas):
    """يعيد رسم الصفحات لإضافة «صفحة X من Y» بعد معرفة العدد الكلي."""

    number_y = MARGIN_BOTTOM - 9 * mm
    number_size = 8

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._page_states = []
        self.page_labels = {}

    @property
    def page_number(self):
        return self._pageNumber

    def showPage(self):
        self._page_states.append(dict(self.__dict__))
        self._startPage()

    def _draw_page_number(self, total):
        width = self._pagesize[0] if getattr(self, '_pagesize', None) else PAGE_WIDTH
        label = getattr(self, 'page_labels', {}).get(self._pageNumber)
        text = label or f'صفحة {self._pageNumber} من {total}'
        self.setFont(FONT_REGULAR, self.number_size)
        self.setFillColor(MUTED)
        self.drawCentredString(width / 2, self.number_y, ar(text))

    def save(self):
        total = len(self._page_states)
        for state in self._page_states:
            self.__dict__.update(state)
            self._draw_page_number(total)
            pdfcanvas.Canvas.showPage(self)
        pdfcanvas.Canvas.save(self)


def user_display_name(user) -> str:
    """الاسم الكامل للمستخدم في تذييل التقارير — من حسابه أو من بيانات SAP."""
    if not user or not user.is_authenticated:
        return ''
    name = getattr(user, 'full_name', '') or ''
    if not name and getattr(user, 'employee_file_number', ''):
        from accounts.models import Employee
        employee = Employee.objects.filter(
            file_number=user.employee_file_number).only('full_name').first()
        if employee:
            name = employee.full_name
    return name or user.get_full_name() or user.username


TITLE_BOX = ParagraphStyle(
    'PdfTitleBox', fontName=FONT_BOLD, fontSize=16, leading=24,
    alignment=TA_CENTER, textColor=DARK,
)
SUBTITLE_BOX = ParagraphStyle(
    'PdfSubtitleBox', fontName=FONT_REGULAR, fontSize=10, leading=15,
    alignment=TA_CENTER, textColor=MUTED, spaceBefore=1.5 * mm,
)
FILTER_CHIP = ParagraphStyle(
    'PdfFilterChip', fontName=FONT_REGULAR, fontSize=8.5, leading=12,
    alignment=TA_CENTER, textColor=INK,
)
FILTER_LABEL = ParagraphStyle(
    'PdfFilterLabel', fontName=FONT_BOLD, fontSize=9, leading=13,
    alignment=TA_RIGHT, textColor=BRAND,
)


def _title_box(title: str, subtitle: str, content_width: float) -> Table:
    """عنوان التقرير داخل إطار مميز — اللقب أسفل العنوان بنفس الإطار."""
    cells = [_rich(title, TITLE_BOX)]
    if subtitle:
        cells.append(_rich(subtitle, SUBTITLE_BOX))
    box = Table([[cells]], colWidths=[content_width], hAlign='CENTER')
    box.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), HEAD_BG),
        ('BOX', (0, 0), (-1, -1), 0.6, BORDER),
        ('LEFTPADDING', (0, 0), (-1, -1), 10),
        ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    return box


def _filter_chip(raw: str, width: float) -> Paragraph:
    """شارة فلتر واحدة بعرض يناسب محتواها — تلتفّ أسطرها بأمان."""
    chunks = _wrap_line(raw, width - 14, FILTER_CHIP)
    return Paragraph('<br/>'.join(_escape(c) for c in chunks), FILTER_CHIP)


def _filter_band(filters: list[dict], content_width: float) -> list:
    """«الفلاتر المطبقة» — كل فلتر شارة (badge) مستقلة بعرض محتواها،
    تتراصف من اليمين للشمال وتلتفّ على صفوف حسب المساحة."""
    gap = 1.6 * mm
    max_chip = content_width * 0.6
    rows, row, used = [], [], 0.0
    for item in filters:
        raw = f"{item['label']}: {item.get('value') or '—'}"
        natural = pdfmetrics.stringWidth(ar(raw), FONT_REGULAR, 8.5)
        width = min(natural + 14, max_chip)
        if row and used + gap + width > content_width:
            rows.append(row)
            row, used = [], 0.0
        used += (gap if row else 0.0) + width
        row.append((raw, width))
    if row:
        rows.append(row)
    flowables = [_rich('الفلاتر المطبقة', FILTER_LABEL), Spacer(1, 1.2 * mm)]
    for chip_row in rows:
        col_widths, cells, chip_cols = [], [], []
        for idx, (raw, width) in enumerate(reversed(chip_row)):
            if idx:
                col_widths.append(gap)
                cells.append('')
            col_widths.append(width)
            cells.append(_filter_chip(raw, width))
            chip_cols.append(len(col_widths) - 1)
        band = Table([cells], colWidths=col_widths, hAlign='RIGHT')
        style = []
        for c in chip_cols:
            style += [
                ('BOX', (c, 0), (c, 0), 0.5, BORDER),
                ('BACKGROUND', (c, 0), (c, 0), colors.white),
                ('LEFTPADDING', (c, 0), (c, 0), 4),
                ('RIGHTPADDING', (c, 0), (c, 0), 4),
                ('TOPPADDING', (c, 0), (c, 0), 3),
                ('BOTTOMPADDING', (c, 0), (c, 0), 3),
            ]
        band.setStyle(TableStyle(style))
        flowables += [band, Spacer(1, 1.2 * mm)]
    return flowables


def build_pdf(*, title: str, subtitle: str = '', meta=None, sections=None, wide: bool = False,
              filters=None, record_count=None, report_date=None, generated_by: str = '') -> bytes:
    page_size = landscape(A4) if wide else A4
    content_width = page_size[0] - (2 * MARGIN_X)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        leftMargin=MARGIN_X,
        rightMargin=MARGIN_X,
        topMargin=MARGIN_TOP,
        bottomMargin=MARGIN_BOTTOM,
        title=title,
        author='بوابة موارد+',
        creator='بوابة موارد+',
    )
    generated_at = timezone.localtime()
    footer_note = f'{generated_by or title} • {generated_at:%Y-%m-%d %H:%M}'
    if record_count is None:
        story = [_title_box(title, subtitle, content_width)]
        story.append(Spacer(1, 3 * mm))
        if meta:
            story.append(_meta_block(meta, content_width))
    else:
        story = [_title_box(title, '', content_width)]
        date_text = report_date or generated_at.strftime('%Y-%m-%d')
        meta_row = Table(
            [[
                _rich(f'عدد السجلات: {record_count}', REPORT_META_LEFT),
                _rich(f'تاريخ التقرير: {date_text}', REPORT_META_RIGHT),
            ]],
            colWidths=[content_width / 2, content_width / 2], hAlign='RIGHT',
        )
        story.append(meta_row)
    if filters:
        story.append(Spacer(1, 2.5 * mm))
        story.extend(_filter_band(filters, content_width))
    if record_count == 0:
        story.append(_rich('لا توجد بيانات مطابقة لهذا التقرير', EMPTY_NOTE))
    for section in sections or []:
        heading = section.get('heading')
        if heading:
            story.append(_rich(heading, HEADING))
        for paragraph in section.get('paragraphs') or []:
            story.append(_rich(paragraph, BODY))
        table = section.get('table')
        if table and table.get('rows'):
            story.append(Spacer(1, 2 * mm))
            story.append(_data_table(table['headers'], table['rows'], content_width,
                                     table.get('footer', '')))
    decorate = _decorator(page_size, footer_note)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate, canvasmaker=NumberedCanvas)
    return buffer.getvalue()


def pdf_response(*, filename: str, **kwargs) -> HttpResponse:
    response = HttpResponse(build_pdf(**kwargs), content_type='application/pdf')
    ascii_name = re.sub(r'[^A-Za-z0-9._-]+', '-', filename).strip('-.')
    if not ascii_name or ascii_name.lower() == 'pdf':
        ascii_name = 'document.pdf'
    elif not ascii_name.lower().endswith('.pdf'):
        ascii_name += '.pdf'
    response['Content-Disposition'] = (
        f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
    )
    return response


# ---------- شهادة تدريب ----------

def _cert_text(c, text, font, size, color, cx, y, max_w=None):
    """Centered text, fitted without changing the stored certificate data."""
    visual = ar(text)
    width = pdfmetrics.stringWidth(visual, font, size)
    if max_w and width > max_w:
        size *= max_w / width
    c.setFont(font, size)
    c.setFillColor(color)
    c.drawCentredString(cx, y, visual)


def _cert_text_block(c, text, *, cx, top, width, size, color, font=FONT_BOLD):
    """يرسم كتلة نصية متمركزة أسفل ``top`` (إحداثي canvas) ويعيد أدنى y احتلّته.

    يقيس بالارتفاع الحقيقي للسطر (ascent+descent ≈ 1.87em لخط Cairo) فلا تتداخل
    الأسطر الملتفّة أبدًا، ويُرجع أسفل الكتلة ليتمكّن المتصل من التكديس بدقة.
    """
    text = ' '.join(str(text or '').split())
    while True:
        style = ParagraphStyle('CertificateText', fontName=font, fontSize=size)
        lines = _wrap_line(text, width, style)
        if (len(lines) <= 2 and (len(lines) == 1 or size <= 20)) or size <= 10:
            break
        size -= 0.5
    ascent = pdfmetrics.getAscent(font, size)
    descent = pdfmetrics.getDescent(font, size)
    leading = ascent - descent
    first_base = top - ascent
    for index, line in enumerate(lines):
        _cert_text(c, line, font, size, color, cx, first_base - index * leading, width)
    return first_base - (len(lines) - 1) * leading + descent


def _cert_line(c, text, font, size, color, cx, top, max_w=None):
    """سطر واحد متمركز أسفل ``top`` — يعيد أدنى y احتلّها (للتكديس المقاس)."""
    ascent = pdfmetrics.getAscent(font, size)
    descent = pdfmetrics.getDescent(font, size)
    _cert_text(c, text, font, size, color, cx, top - ascent, max_w)
    return top - ascent + descent


def _cert_diamond(c, x, y, size, color):
    """معيّن صغير مدوّر 45° — زخرفة موحّدة لإطارات الشهادة."""
    c.saveState()
    c.translate(x, y)
    c.rotate(45)
    c.setFillColor(color)
    c.rect(-size / 2, -size / 2, size, size, fill=1, stroke=0)
    c.restoreState()


def _cert_embossed_mark(c, x, y, scale=1.0):
    """Decorative blind-emboss effect; no issuer seal, signature or approval claim."""
    from math import cos, sin, tau

    c.saveState()
    c.translate(x, y)
    if scale != 1.0:
        c.scale(scale, scale)
    c.setFillColor(colors.HexColor('#F5F3EC'))
    c.circle(0, 0, 48, fill=1, stroke=0)
    # Opposed shadow/highlight edges imitate an impression in uncoated paper.
    dove_variants = _dove_variants()
    for pass_index, (dx, dy, color, weight) in enumerate([
        (-0.8, 0.8, '#DEDACF', 1.7),
        (0.8, -0.8, '#FFFFFF', 1.7),
        (0, 0, '#E9E5DB', 0.55),
    ]):
        c.saveState()
        c.translate(dx, dy)
        c.setStrokeColor(colors.HexColor(color))
        c.setLineWidth(weight)
        rim = c.beginPath()
        for index in range(128):
            angle = tau * index / 128
            radius = 49.5 if index % 4 in (1, 2) else 51
            px, py = radius * cos(angle), radius * sin(angle)
            if index == 0:
                rim.moveTo(px, py)
            else:
                rim.lineTo(px, py)
        rim.close()
        c.drawPath(rim)
        c.circle(0, 0, 43, fill=0, stroke=1)
        c.circle(0, 0, 37, fill=0, stroke=1)
        for index in range(48):
            angle = tau * index / 48
            c.line(45 * cos(angle), 45 * sin(angle), 47 * cos(angle), 47 * sin(angle))
        if dove_variants:
            img, w_px, h_px = dove_variants[pass_index]
            dw = 62.0
            dh = dw * h_px / w_px
            c.drawImage(img, -dw / 2, -dh / 2, width=dw, height=dh, mask='auto',
                        preserveAspectRatio=True)
        c.restoreState()
    c.restoreState()


def _draw_certificate_page(c, certificate, *, verification_url=None):
    """يرسم شهادة واحدة على canvas صفحة أفقية موجودة — مشترك بين الإصدار المفرد والجماعي."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    page_w, page_h = landscape(A4)
    green = colors.HexColor('#0F3D2E')
    green_frame = colors.HexColor('#1E5C44')
    gold = colors.HexColor('#B08A3E')
    gold_light = colors.HexColor('#DCC79B')
    paper = colors.HexColor('#FBF8F1')
    muted = MUTED
    safe_margin = 12 * mm
    frame = safe_margin + 2
    outer = 9 * mm
    left, right = 62, page_w - 62
    cx = page_w / 2
    content_width = page_w - 150

    c.setFillColor(paper)
    c.rect(0, 0, page_w, page_h, fill=1, stroke=0)

    # زخارف قوسية خافتة في زاويتين متقابلتين — خلفية فاخرة لا تزاحم النص.
    c.saveState()
    clip = c.beginPath()
    clip.rect(frame, frame, page_w - 2 * frame, page_h - 2 * frame)
    c.clipPath(clip, stroke=0, fill=0)
    c.setStrokeColor(colors.HexColor('#E0EAE3'))
    c.setLineWidth(0.45)
    for radius in range(120, 170, 8):
        c.circle(-30, -15, radius, stroke=1, fill=0)
    for radius in range(120, 170, 8):
        c.circle(page_w + 30, page_h + 15, radius, stroke=1, fill=0)
    c.restoreState()

    # إطار مزدوج: خط ذهبي خارجي رفيع + إطار أخضر داخلي بعقد ذهبية على الزوايا.
    c.setStrokeColor(gold_light)
    c.setLineWidth(0.8)
    c.rect(outer, outer, page_w - 2 * outer, page_h - 2 * outer, fill=0, stroke=1)
    c.setStrokeColor(green_frame)
    c.setLineWidth(1.0)
    c.rect(frame, frame, page_w - 2 * frame, page_h - 2 * frame, fill=0, stroke=1)
    c.setStrokeColor(colors.HexColor('#DCE8E1'))
    c.setLineWidth(0.5)
    c.rect(frame + 4.5, frame + 4.5, page_w - 2 * (frame + 4.5), page_h - 2 * (frame + 4.5), fill=0, stroke=1)
    for x, y in ((frame, frame), (page_w - frame, frame),
                 (frame, page_h - frame), (page_w - frame, page_h - frame)):
        _cert_diamond(c, x, y, 7, green_frame)
        _cert_diamond(c, x, y, 3, gold)

    # الترويسة: الشعار يسارًا والهوية يمينًا، ثم قاعدة مزدوجة بعقدة مركزية.
    # الشعار 567×155 — عرضه 230 بارتفاع ~63 يمتد لأسفل مع إبقاء قمته أسفل
    # الإطار الداخلي (559) بهامش آمن.
    logo = _letterhead()
    if logo is not None:
        image_w, image_h = logo.getSize()
        logo_w = 230
        c.drawImage(logo, left, 480, width=logo_w, height=logo_w * image_h / image_w,
                    mask=[245, 255, 245, 255, 255, 255], preserveAspectRatio=True)
    c.setFillColor(green)
    c.setFont(FONT_BOLD, 26)
    c.drawRightString(right, 516, ar('البريد المصري'))
    c.setFont(FONT_REGULAR, 12)
    c.setFillColor(muted)
    c.drawRightString(right, 482, ar('مساعد رئيس مجلس الإدارة للموارد البشرية'))
    c.setStrokeColor(gold)
    c.setLineWidth(1.6)
    c.line(left, 464, right, 464)
    c.setStrokeColor(colors.HexColor('#D9CCAE'))
    c.setLineWidth(0.5)
    c.line(left, 459.5, right, 459.5)
    _cert_diamond(c, cx, 464, 6, gold)
    _cert_diamond(c, left, 464, 3.5, green_frame)
    _cert_diamond(c, right, 464, 3.5, green_frame)

    # المحتوى يُكدَّس بقياس فعلي لارتفاع كل سطر (ascent/descent لخط Cairo ≈1.87em)
    # فلا تتداخل الأسطر أو الأقسام مهما التفت النصوص إلى سطرين.
    cursor = 454.0
    gap = 6.0

    # عنوان الشهادة بذهبي فاخر مع خطوط وزخارف جانبية متناسقة.
    title = certificate.get_type_display()
    title_ascent = pdfmetrics.getAscent(FONT_BOLD, 26)
    title_base = cursor - title_ascent
    _cert_text(c, title, FONT_BOLD, 26, green, cx, title_base)
    title_w = pdfmetrics.stringWidth(ar(title), FONT_BOLD, 26)
    ornament_y = title_base + title_ascent * 0.45
    for sign in (-1, 1):
        inner_x = cx + sign * (title_w / 2 + 24)
        outer_x = cx + sign * (title_w / 2 + 112)
        c.setStrokeColor(colors.HexColor('#C9D8CF'))
        c.setLineWidth(0.8)
        c.line(inner_x, ornament_y, outer_x, ornament_y)
        _cert_diamond(c, cx + sign * (title_w / 2 + 12), ornament_y, 4, green_frame)
    cursor = title_base + pdfmetrics.getDescent(FONT_BOLD, 26) - gap

    # تسمية إنجليزية صغيرة متباعدة تحت العنوان — لمسة دولية فاخرة.
    type_en = {'Pass': 'CERTIFICATE OF COMPLETION',
               'Attendance': 'CERTIFICATE OF ATTENDANCE'}.get(certificate.type, 'CERTIFICATE')
    cursor = _cert_line(c, ' '.join(type_en), FONT_REGULAR, 9, muted, cx, cursor) - gap

    cursor = _cert_line(c, 'يشهد قطاع إدارة وتنمية رأس المال البشري بأن',
                        FONT_REGULAR, 12, muted, cx, cursor, content_width) - gap

    name_bottom = _cert_text_block(c, certificate.employee_name, cx=cx, top=cursor,
                                   width=content_width, size=30, color=green)
    # زخرفة رفيعة تحت الاسم داخل الفراغ المقاس — لا تلمس النص مهما كان طوله.
    flourish_y = name_bottom - 5
    c.setStrokeColor(colors.HexColor('#C4D8CC'))
    c.setLineWidth(0.8)
    c.line(cx - 96, flourish_y, cx - 22, flourish_y)
    c.line(cx + 22, flourish_y, cx + 96, flourish_y)
    _cert_diamond(c, cx, flourish_y, 4.5, green_frame)
    cursor = flourish_y - 5 - gap

    statement = 'قد اجتاز البرنامج التدريبي' if certificate.type == 'Pass' else 'قد حضر البرنامج التدريبي'
    cursor = _cert_line(c, statement, FONT_REGULAR, 12, muted, cx, cursor) - gap

    prog_bottom = _cert_text_block(c, certificate.program_name, cx=cx, top=cursor,
                                   width=content_width - 16, size=20, color=INK)
    cursor = prog_bottom - gap

    # حقائق البرنامج في ثلاثة أعمدة أنيقة بخط ذهبي فاتح — ارتفاعها مقاس أيضًا.
    hours = format(certificate.hours, 'f')
    if '.' in hours:
        hours = hours.rstrip('0').rstrip('.')
    entries = [
        ('بداية البرنامج', certificate.from_date.strftime('%d / %m / %Y')),
        ('نهاية البرنامج', certificate.to_date.strftime('%d / %m / %Y')),
        ('الساعات التدريبية', hours),
    ]
    label_base = cursor - pdfmetrics.getAscent(FONT_REGULAR, 9.5)
    value_base = (label_base + pdfmetrics.getDescent(FONT_REGULAR, 9.5) - 3
                  - pdfmetrics.getAscent(FONT_BOLD, 12))
    facts_bottom = value_base + pdfmetrics.getDescent(FONT_BOLD, 12)
    facts_width = 510
    # شريط ذهبي فاتح مستدير يوحّد حقائق البرنامج — مظهر بطاقة معلومات حديث.
    band_w = facts_width + 64
    band_top = label_base + pdfmetrics.getAscent(FONT_REGULAR, 9.5) + 6
    band_bottom = facts_bottom - 4
    c.setFillColor(colors.HexColor('#EDF4EF'))
    c.setStrokeColor(colors.HexColor('#C9DCCF'))
    c.setLineWidth(0.6)
    c.roundRect(cx - band_w / 2, band_bottom, band_w, band_top - band_bottom, 9,
               fill=1, stroke=1)
    for index, (label, value) in enumerate(entries):
        x = cx + facts_width / 2 - (index + 0.5) * facts_width / 3
        _cert_text(c, label, FONT_REGULAR, 9.5, muted, x, label_base)
        _cert_text(c, value, FONT_BOLD, 12, green, x, value_base)
        if index < 2:
            separator = cx + facts_width / 2 - (index + 1) * facts_width / 3
            c.setStrokeColor(colors.HexColor('#C4D8CC'))
            c.setLineWidth(0.55)
            c.line(separator, value_base - 3, separator, label_base + 3)

    # خط فاصل رفيع بين منطقة البيانات وتوقيع/تحقق أسفل الشهادة — بسقف ثابت
    # حتى لا يقترب من QR/الختم حتى لو التفت النصوص لأسطر إضافية.
    cursor = min(facts_bottom - 8, 148.0)
    c.setStrokeColor(colors.HexColor('#E4D9BE'))
    c.setLineWidth(0.5)
    c.line(left + 30, cursor, right - 30, cursor)

    # ختم بارز في الفراغ بين ختم الاعتماد (الوسط) وQR التحقق (الشمال).
    _cert_embossed_mark(c, 263, 101, scale=0.65)

    # توقيع وختم في صف واحد، مع QR للتحقق في الطرف الأيسر.
    for x, label in [(cx, 'الختم'), (right - 81, 'التوقيع والاعتماد')]:
        c.setStrokeColor(green_frame)
        c.setLineWidth(0.7)
        c.line(x - 72, 100, x + 72, 100)
        _cert_text(c, label, FONT_REGULAR, 10.5, muted, x, 82)
    qr_cx, qr_y, qr_size = 150, 84, 52
    qr = QrCodeWidget(verification_url or certificate.code, barLevel='M')
    x0, y0, x1, y1 = qr.getBounds()
    drawing = Drawing(qr_size, qr_size, transform=[qr_size / (x1 - x0), 0, 0, qr_size / (y1 - y0), 0, 0])
    drawing.add(qr)
    renderPDF.draw(drawing, c, qr_cx - qr_size / 2, qr_y)
    _cert_text(c, 'التحقق من الشهادة', FONT_REGULAR, 7.5, muted, qr_cx, 75)
    _cert_text(c, certificate.code, FONT_REGULAR, 7, green, qr_cx, 63, 170)
    if verification_url:
        c.linkURL(verification_url, (qr_cx - 85, 60, qr_cx + 85, 139), relative=0, thickness=0)
    issued = timezone.localtime(certificate.issued_at).strftime('%d/%m/%Y') if certificate.issued_at else '-'
    c.setFont(FONT_REGULAR, 8)
    c.setFillColor(muted)
    c.drawString(left + 42, 55, ar(f'تاريخ الإصدار: {issued}'))
    c.drawRightString(right, 55, ar(f'رقم الملف: {certificate.employee_file_number}'))
    _cert_diamond(c, cx, 56, 3.5, green_frame)

    if certificate.revoked:
        c.saveState()
        c.translate(cx, 330)
        c.rotate(-20)
        c.setFillColor(colors.Color(0.70, 0.10, 0.08, alpha=0.18))
        c.setFont(FONT_BOLD, 58)
        c.drawCentredString(0, 0, ar('شهادة ملغاة'))
        c.restoreState()
        _cert_text(c, 'هذه الشهادة ملغاة وغير سارية', FONT_BOLD, 10,
                   colors.HexColor('#B3261E'), cx, 55)

    c.showPage()


def build_certificate_pdf(certificate, *, verification_url=None) -> bytes:
    """Centered landscape certificate; every printed element stays inside 12 mm."""
    page_w, page_h = landscape(A4)
    buffer = io.BytesIO()
    c = pdfcanvas.Canvas(buffer, pagesize=(page_w, page_h), initialFontName=FONT_REGULAR)
    c.setTitle(f'{certificate.get_type_display()} - {certificate.code}')
    c.setAuthor('البريد المصري - قطاع إدارة وتنمية رأس المال البشري')
    _draw_certificate_page(c, certificate, verification_url=verification_url)
    c.save()
    return buffer.getvalue()


def build_certificates_pdf(certificates, *, verification_url_for=None) -> bytes:
    """عدة شهادات في ملف PDF واحد — صفحة أفقية لكل شهادة بنفس تخطيط الإصدار المفرد."""
    page_w, page_h = landscape(A4)
    buffer = io.BytesIO()
    c = pdfcanvas.Canvas(buffer, pagesize=(page_w, page_h), initialFontName=FONT_REGULAR)
    c.setAuthor('البريد المصري - قطاع إدارة وتنمية رأس المال البشري')
    for certificate in certificates:
        url = verification_url_for(certificate) if verification_url_for else None
        _draw_certificate_page(c, certificate, verification_url=url)
    c.save()
    return buffer.getvalue()
