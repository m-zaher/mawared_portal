import csv
import io
from datetime import datetime

from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.urls import reverse
from django.views.generic import TemplateView

from accounts.permissions import Caps, CapabilityRequiredMixin
from core.pdf import pdf_response, user_display_name
from core.services import audit
from core.table import export_xlsx_sections

from ..models import Certificate
from ..report_builder import DETAIL_LIMIT, ReportFilters, build, filter_choices, resolve_filters
from ..report_catalog import categories, definition, format_cell, format_export, is_wide

REPORT_PAGE_SIZE = 50


class ReportsView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_REPORTS
    template_name = 'training/reports.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        sections = []
        search = self.request.GET.get('q', '').strip()
        for group in categories():
            reports = [
                {
                    **report,
                    'url': reverse('training:report_kind', kwargs={'kind': report['key']}),
                    'filter_count': len(report['filters']),
                }
                for report in group['reports']
                if not search or search.casefold() in (report['title'] + ' ' + report['description'] + ' ' + report['key']).casefold()
            ]
            if reports:
                sections.append({'name': group['name'], 'reports': reports})
        context.update(
            page_title='تقارير التدريب',
            page_subtitle='كتالوج تقارير تفصيلية قابلة للتصفية والتصدير إلى Excel وPDF',
            page_icon='chart',
            sections=sections,
            search=search,
            report_count=sum(len(section['reports']) for section in sections),
        )
        return context


class ReportDetailView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_REPORTS
    template_name = 'training/report_detail.html'
    kind = None

    def get_kind(self):
        return self.kind or self.kwargs.get('kind')

    def dispatch(self, request, *args, **kwargs):
        self.report = definition(self.get_kind())
        if self.report is None:
            raise Http404('تقرير غير معروف')
        request.breadcrumb_chain = [
            {'label': 'تقارير التدريب', 'url': reverse('training:reports')},
            {'label': self.report['title']},
        ]
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        filters = ReportFilters(request.GET)
        error = filters.validate(self.report)
        rows = [] if error else (build(request.user, self.report['key'], filters) or [])
        columns = list(rows[0].keys()) if rows else []

        export = (request.GET.get('export') or '').lower()
        if not error and export in {'csv', 'xlsx', 'pdf'}:
            return self._export(request, filters, rows, columns, export)

        paginator = Paginator(rows, REPORT_PAGE_SIZE)
        page = paginator.get_page(request.GET.get('page'))
        applied = [] if error else resolve_filters(self.report, filters, request.user)
        fields = filter_choices(self.report, request.user, filters)
        for field in fields:
            field['value'] = request.GET.get(field['key'], '')

        context = self.get_context_data(
            report=self.report,
            filter_error=error,
            detail_limit=DETAIL_LIMIT,
            filters=applied,
            filter_fields=fields,
            columns=columns,
            page_obj=page,
            total=len(rows),
            rows=[{'cells': [{'key': key, 'value': format_cell(value)} for key, value in row.items()]}
                  for row in page.object_list],
            wide=is_wide(columns),
            page_title=self.report['title'],
            page_subtitle=self.report['description'],
            page_icon=self.report['icon'],
            back_url=reverse('training:reports'),
        )
        return self.render_to_response(context, status=400 if error else 200)

    def _export(self, request, filters, rows, columns, export):
        applied = resolve_filters(self.report, filters, request.user)
        audit(
            actor=request.user, action='ExportReport', module='training', entity='Report',
            entity_id=self.report['key'],
            details=f"{self.report['title']} ({export}, {len(rows)} سجل)", request=request,
        )
        stamp = datetime.now().strftime('%Y%m%d')
        base = f"report-{self.report['key']}-{stamp}"
        if export == 'csv':
            return self._csv(base, columns, rows)
        if export == 'xlsx':
            return self._excel(base, columns, rows, applied)
        return self._pdf(base, columns, rows, applied)

    def _csv(self, base, columns, rows):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([self.report['title']])
        writer.writerow(['تاريخ الإنشاء', datetime.now().strftime('%Y-%m-%d %H:%M')])
        writer.writerow(['عدد السجلات', len(rows)])
        writer.writerow(['ملاحظة', self.report['description']])
        writer.writerow(['حد العرض', f'التقارير التفصيلية تعرض حتى {DETAIL_LIMIT} سجل مصدر؛ ضيّق الفترة عند بلوغ الحد.'])
        writer.writerow([])
        if columns:
            writer.writerow(columns)
            for row in rows:
                writer.writerow([self._spreadsheet_value(row.get(column)) for column in columns])
        content = '\ufeff' + buffer.getvalue()
        response = HttpResponse(content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{base}.csv"'
        return response

    @staticmethod
    def _spreadsheet_value(value):
        if isinstance(value, (int, float)):
            return value
        from decimal import Decimal
        if isinstance(value, Decimal):
            return value
        text = format_export(value)
        return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text

    def _excel(self, base, columns, rows, applied):
        metadata = [
            ['التقرير', self.report['title']], ['الوصف', self.report['description']],
            ['عدد السجلات المعروضة', len(rows)],
            ['حد العرض', f'حتى {DETAIL_LIMIT} سجل مصدر للتقارير التفصيلية؛ ضيّق الفترة عند بلوغ الحد.'],
            *[[item['label'], item['value']] for item in applied],
        ]
        return export_xlsx_sections(base, self.report['title'], [
            {'heading': 'الفلاتر المطبقة', 'headers': ['البيان', 'القيمة'],
             'rows': [[self._spreadsheet_value(v) for v in row] for row in metadata]},
            {'heading': 'البيانات', 'headers': columns,
             'rows': [[self._spreadsheet_value(row.get(column)) for column in columns] for row in rows]},
        ])

    def _pdf(self, base, columns, rows, applied):
        generated_by = user_display_name(self.request.user)
        sections = [{'paragraphs': [self.report['description'],
            f'المعروض: {len(rows)} سجل. التقارير التفصيلية محدودة بـ {DETAIL_LIMIT} سجل مصدر؛ ضيّق الفترة عند بلوغ الحد.']}]
        # Repeat row numbers across column groups instead of crushing wide tables.
        for offset in range(0, len(columns), 6):
            selected = columns[offset:offset + 6]
            sections.append({
                'heading': f'البيانات — جزء {offset // 6 + 1}' if len(columns) > 6 else 'البيانات',
                'table': {'headers': ['م'] + selected,
                          'rows': [[str(index)] + [format_export(row.get(column)) for column in selected]
                                   for index, row in enumerate(rows, start=1)]},
            })
        return pdf_response(
            filename=f'{base}.pdf',
            title=self.report['title'],
            sections=sections,
            wide=is_wide(columns),
            filters=applied,
            record_count=len(rows),
            report_date=datetime.now().strftime('%Y-%m-%d'),
            generated_by=generated_by,
        )


class ReportEventsView(ReportDetailView):
    kind = 'events'


class ReportNominationsView(ReportDetailView):
    kind = 'nominations'


class ReportResultsView(ReportDetailView):
    kind = 'results'


class ReportCostsView(ReportDetailView):
    kind = 'costs'


class CertificateVerifyView(CapabilityRequiredMixin, TemplateView):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/verify_certificate.html'

    def get_context_data(self, **kwargs):
        code = self.request.GET.get('code', '').strip()
        certificate = None
        if code:
            certificate = Certificate.objects.filter(code=code).select_related('event').first()
        context = super().get_context_data(**kwargs)
        context.update(page_title='التحقق من شهادة',
                       page_subtitle='أدخل رقم الشهادة للتحقق من صحتها',
                       page_icon='shield', certificate=certificate, code=code)
        return context
