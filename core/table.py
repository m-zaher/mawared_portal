"""نظام جداول موحّد: تصفية على الأعمدة، ترتيب، ترقيم صفحات، وتصدير PDF/Excel/CSV.

يعتمد على التصيير من جهة الخادم حفاظًا على الأداء مع نمو البيانات، ويوحّد السلوك
عبر كل شاشات القوائم بدل تكرار المنطق في كل عرض.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote

from django.db.models import Q, QuerySet
from django.http import HttpResponse
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.views.generic import ListView

from .pdf import pdf_response, user_display_name
from .services import audit


def _attachment(filename: str, content: bytes, content_type: str, extension: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    ascii_stem = filename.encode('ascii', 'ignore').decode('ascii').strip(' -_.')
    ascii_name = f'{ascii_stem}.{extension}' if ascii_stem else f'export.{extension}'
    ascii_name = ascii_name.replace('"', '')
    response['Content-Disposition'] = (
        f"attachment; filename=\"{ascii_name}\"; "
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )
    return response


def export_csv(filename: str, headers: list[str], data: list[list[str]]) -> HttpResponse:
    buffer = io.StringIO()
    buffer.write('﻿')  # BOM لدعم العربية في Excel
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerows(data)
    return _attachment(filename + '.csv', buffer.getvalue().encode('utf-8'),
                       'text/csv; charset=utf-8', 'csv')


def export_csv_sections(filename: str, title: str, sections: list[dict]) -> HttpResponse:
    """CSV لأقسام متعددة (تبويب به أكثر من جدول): عنوان المستند ثم كل قسم
    بسطر عنوانه وصفّ رأسه وبياناته."""
    from django.utils import timezone
    buffer = io.StringIO()
    buffer.write('﻿')  # BOM لدعم العربية في Excel
    writer = csv.writer(buffer)
    writer.writerow([title])
    writer.writerow(['تاريخ الإنشاء', timezone.localtime().strftime('%Y-%m-%d %H:%M')])
    for section in sections:
        writer.writerow([])
        if section.get('heading'):
            writer.writerow([section['heading']])
        headers = section.get('headers') or []
        rows = section.get('rows') or []
        if headers:
            writer.writerow(headers)
            writer.writerows(rows)
        elif rows:
            writer.writerows(rows)
    return _attachment(filename + '.csv', buffer.getvalue().encode('utf-8'),
                       'text/csv; charset=utf-8', 'csv')


def export_xlsx_sections(filename: str, title: str, sections: list[dict]) -> HttpResponse:
    """Excel بأوراق متعددة — ورقة لكل قسم/جدول، بنفس تنسيق export_xlsx."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.properties.title = title
    head_font = Font(name='Calibri', bold=True, color='FFFFFF', size=11)
    title_font = Font(name='Calibri', bold=True, size=12)
    head_fill = PatternFill('solid', fgColor='087F5B')
    head_align = Alignment(horizontal='right', vertical='center')
    wrap = Alignment(horizontal='right', vertical='top', wrap_text=True)
    used_names = set()
    for index, section in enumerate(sections, start=1):
        headers = section.get('headers') or []
        data = section.get('rows') or []
        if not headers and not data:
            continue
        base = re.sub(r'[:\\/*?\[\]]', '', section.get('heading') or f'بيانات {index}')[:31] \
            or f'بيانات {index}'
        name, serial = base, 1
        while name in used_names:
            serial += 1
            name = f'{base[:27]}-{serial}'[:31]
        used_names.add(name)
        sheet = workbook.create_sheet(name)
        sheet.sheet_view.rightToLeft = True
        row_no = 1
        if section.get('heading'):
            sheet.cell(row=row_no, column=1, value=section['heading']).font = title_font
            row_no += 1
        if headers:
            for col, header in enumerate(headers, start=1):
                cell = sheet.cell(row=row_no, column=col, value=header)
                cell.font = head_font
                cell.fill = head_fill
                cell.alignment = head_align
            for row in data:
                sheet.append(row)
                for cell in sheet[sheet.max_row]:
                    cell.alignment = wrap
            for col in range(1, len(headers) + 1):
                width = len(str(headers[col - 1]))
                for row in data:
                    if col - 1 < len(row):
                        width = max(width, len(str(row[col - 1])))
                sheet.column_dimensions[get_column_letter(col)].width = min(48, max(12, width + 4))
            sheet.freeze_panes = f'A{row_no + 1}'
        else:
            for row in data:
                sheet.append(row)
    if not workbook.sheetnames:
        workbook.create_sheet('بيانات')
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _attachment(filename + '.xlsx', buffer.getvalue(),
                       'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'xlsx')


def export_xlsx(filename: str, title: str, headers: list[str], data: list[list[str]]) -> HttpResponse:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = re.sub(r'[:\\/*?\[\]]', '', title)[:31] or 'تقرير'
    sheet.sheet_view.rightToLeft = True
    head_font = Font(name='Calibri', bold=True, color='FFFFFF', size=11)
    head_fill = PatternFill('solid', fgColor='087F5B')
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = head_font
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal='right', vertical='center')
    wrap = Alignment(horizontal='right', vertical='top', wrap_text=True)
    for row in data:
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            cell.alignment = wrap
    for index, header in enumerate(headers, start=1):
        width = max(len(header), *(len(row[index - 1]) for row in data)) if data else len(header)
        sheet.column_dimensions[get_column_letter(index)].width = min(48, max(12, width + 4))
    sheet.freeze_panes = 'A2'
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _attachment(filename + '.xlsx', buffer.getvalue(),
                       'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'xlsx')


@dataclass
class Column:
    key: str
    label: str
    filter: str = 'text'  # text | select | none
    options: list = field(default_factory=list)  # [{'value': ..., 'label': ...}]
    filter_field: str | list | None = None
    cast: str = 'str'  # str | int | bool
    sort_field: str | None = None
    align: str = 'start'
    exportable: bool = True
    export: Callable | None = None
    url: Callable | None = None
    tone: Callable | None = None
    sub: Callable | None = None
    pick: Callable | None = None  # يعيد True لإظهار خانة اختيار في الصف
    pick_name: str = 'ids'


def _cast_value(raw: str, cast: str):
    if cast == 'int':
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None
    if cast == 'bool':
        return raw.strip().lower() in ('1', 'true', 'yes', 'on')
    return raw


def _cell_text(column: Column, row) -> str:
    value = column.export(row) if column.export else getattr(row, column.key, '')
    if value is None:
        return ''
    return str(value)


class TableMixin(ListView):
    """يضيف التصفية والترتيب والترقيم والتصدير إلى أي عرض قائمة.

    يعرّف العرض الفرعي ``get_base_queryset`` و``table_columns`` و``table_search_fields``.
    """

    table_columns: list[Column] = []
    table_search_fields: list[str] = []
    table_export_name = 'table'
    table_export_title = 'تقرير'
    table_audit_entity = ''
    table_page_sizes = (10, 25, 50, 100)
    table_default_size = 25
    table_max_export = 5000
    table_actions_dropdown = True

    def get_base_queryset(self) -> QuerySet:
        raise NotImplementedError

    def get_column_options(self, column: Column) -> list:
        return column.options

    def get_row_url(self, obj):
        return ''

    def get_row_modal(self, obj):
        return ''

    def get_row_actions(self, obj) -> list:
        return []

    def get_row_cells(self, obj) -> list[dict]:
        cells = []
        for column in self.table_columns:
            value = column.export(obj) if column.export else getattr(obj, column.key, '')
            if value is None:
                value = ''
            cell = {
                'value': value,
                'url': column.url(obj) if column.url else '',
                'tone': column.tone(obj) if column.tone else '',
                'sub': column.sub(obj) if column.sub else '',
                'align': column.align,
                'key': column.key,
                'pick': bool(column.pick and column.pick(obj)),
                'pick_name': column.pick_name,
            }
            if isinstance(value, str) and '\n' in value:
                cell['raw'] = mark_safe('<br>'.join(escape(line) for line in value.splitlines()))
            cells.append(cell)
        return cells

    def apply_filters(self, queryset: QuerySet) -> QuerySet:
        params = self.request.GET
        term = params.get('q', '').strip()
        if term and self.table_search_fields:
            query = Q()
            for name in self.table_search_fields:
                query |= Q(**{f'{name}__icontains': term})
            queryset = queryset.filter(query)
        for column in self.table_columns:
            if column.filter == 'none':
                continue
            raw = params.get(f'f_{column.key}', '').strip()
            if not raw:
                continue
            target = column.filter_field or column.key
            if column.filter == 'select':
                value = _cast_value(raw, column.cast)
                if value is None or value == '':
                    continue
                names = target if isinstance(target, list) else [target]
                query = Q()
                for name in names:
                    query |= Q(**{name: value})
                queryset = queryset.filter(query)
            else:
                names = target if isinstance(target, list) else [target]
                query = Q()
                for name in names:
                    query |= Q(**{f'{name}__icontains': raw})
                queryset = queryset.filter(query)
        return queryset

    def apply_sort(self, queryset: QuerySet) -> QuerySet:
        key = self.request.GET.get('sort', '').strip()
        column = next((c for c in self.table_columns if c.key == key and c.sort_field), None)
        if not column:
            return queryset
        prefix = '-' if self.request.GET.get('dir', 'asc') == 'desc' else ''
        return queryset.order_by(f'{prefix}{column.sort_field}')

    def get_queryset(self) -> QuerySet:
        return self.apply_sort(self.apply_filters(self.get_base_queryset()))

    def table_url(self, **changes) -> str:
        """رابط القائمة الحالية بعد تغيير بعض معاييرها — يُستخدم في الفلاتر السريعة."""
        params = self.request.GET.copy()
        if 'page' in params:
            params.pop('page')
        for key, value in changes.items():
            if value in (None, ''):
                if key in params:
                    params.pop(key)
            else:
                params[key] = value
        query = params.urlencode()
        return f'?{query}' if query else '?'

    def get_paginate_by(self, queryset) -> int:
        try:
            size = int(self.request.GET.get('size', ''))
        except (TypeError, ValueError):
            size = self.table_default_size
        return size if size in self.table_page_sizes else self.table_default_size

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        page_objects = list(context.get('object_list', []))
        self.prepare_table_rows(page_objects)
        params = self.request.GET
        sort_key = params.get('sort', '')
        sort_dir = params.get('dir', 'asc')
        columns = []
        active = 0
        for column in self.table_columns:
            value = params.get(f'f_{column.key}', '') if column.filter != 'none' else ''
            if value.strip():
                active += 1
            sorted_dir = sort_dir if sort_key == column.key and column.sort_field else ''
            columns.append({
                'key': column.key,
                'label': column.label,
                'filter': column.filter,
                'options': self.get_column_options(column),
                'value': value,
                'sortable': bool(column.sort_field),
                'align': column.align,
                'sorted': sorted_dir,
                'next_dir': 'desc' if sorted_dir == 'asc' else 'asc',
            })
        context.update(
            table_columns=columns,
            table_colspan=len(columns),
            search_term=params.get('q', ''),
            sort_key=sort_key,
            sort_dir=sort_dir,
            table_size=self.get_paginate_by(None),
            table_page_sizes=self.table_page_sizes,
            table_filter_count=active,
            table_has_criteria=bool(params.get('q', '').strip()) or active > 0,
            table_show_filters=active > 0,
            table_actions_dropdown=self.table_actions_dropdown,
            table_rows=[
                {
                    'obj': obj,
                    'cells': self.get_row_cells(obj),
                    'url': self.get_row_url(obj),
                    'modal': self.get_row_modal(obj),
                    'actions': self.get_row_actions(obj),
                }
                for obj in page_objects
            ],
            table_total=context['paginator'].count if context.get('paginator') else len(page_objects),
        )
        return context

    def get(self, request, *args, **kwargs):
        fmt = request.GET.get('export', '').lower()
        if fmt in ('pdf', 'xlsx', 'csv'):
            return self.render_export(fmt)
        return super().get(request, *args, **kwargs)

    def export_columns(self) -> list[Column]:
        return [c for c in self.table_columns if c.exportable]

    def prepare_table_rows(self, rows: list) -> list:
        return rows

    def _applied_filters(self) -> list:
        """الفلاتر والبحث النشطة بصيغة جاهزة لشريط «الفلاتر المطبقة» في PDF."""
        params = self.request.GET
        applied = []
        term = params.get('q', '').strip()
        if term:
            applied.append({'label': 'بحث', 'value': term})
        for column in self.table_columns:
            if column.filter == 'none':
                continue
            raw = params.get(f'f_{column.key}', '').strip()
            if not raw:
                continue
            value = raw
            if column.filter == 'select':
                option = next(
                    (o for o in self.get_column_options(column)
                     if str(o.get('value')).lower() == raw.lower()), None)
                if option:
                    value = option.get('label', raw)
            applied.append({'label': column.label, 'value': value})
        return applied

    def render_export(self, fmt: str) -> HttpResponse:
        queryset = self.get_queryset()
        total = queryset.count()
        rows = self.prepare_table_rows(list(queryset[:self.table_max_export]))
        columns = self.export_columns()
        headers = [c.label for c in columns]
        data = [[_cell_text(c, row) for c in columns] for row in rows]
        truncated = total > self.table_max_export

        audit(actor=self.request.user, action=f'{self.table_audit_entity}Exported',
              entity=self.table_audit_entity, details=f'{fmt} · {len(data)} rows', request=self.request)

        subtitle = ''
        if truncated:
            subtitle = f'اقتصر التصدير على أول {self.table_max_export} سجل من أصل {total}'
        if fmt == 'pdf':
            return pdf_response(
                filename=f'{self.table_export_name}.pdf',
                title=self.table_export_title,
                subtitle=subtitle,
                filters=self._applied_filters(),
                wide=len(columns) > 5,
                sections=[{'table': {'headers': headers, 'rows': data,
                                     'footer': f'عدد السجلات: {len(data)}'}}],
                generated_by=user_display_name(self.request.user),
            )
        if fmt == 'xlsx':
            return export_xlsx(self.table_export_name, self.table_export_title, headers, data)
        return export_csv(self.table_export_name, headers, data)