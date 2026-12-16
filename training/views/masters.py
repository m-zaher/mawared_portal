from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import quote, urlencode

from functools import cached_property

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import models, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.utils.html import escape as html_escape
from django.utils.safestring import mark_safe
from django.views.generic import CreateView, TemplateView, UpdateView, View

from accounts.permissions import Caps, CapabilityRequiredMixin
from core.pdf import pdf_date, pdf_datetime, pdf_response, user_display_name
from core.modals import (
    ModalFormMixin as CoreModalFormMixin, is_modal_request, modal_done, modal_next, modal_target,
)
from core.services import audit, safe_internal_url
from core.table import Column, TableMixin, export_csv, export_xlsx
from core.templatetags.portal import icon

from ..forms import (
    CenterEquipmentForm, CenterEquipmentNeedForm, CenterEquipmentNeedFulfillForm,
    MaterialProgramLinkForm, ProgramJobLinkForm,
    ProgramMaterialLinkForm, TrainingCenterForm,
    build_model_form, build_resource_form, material_program_options,
    program_material_options, upload_error,
)
from ..access import hall_schedule_events
from ..report_builder import ReportFilters, build, resolve_filters
from ..report_catalog import definition, format_export, is_wide
from ..models import (
    CenterEquipment, CenterEquipmentNeed, Coordinator, EquipmentType, EVENT_STATUS_CHOICES,
    EventGroup, Hall, JobTitle, MaterialVersion, NameOf, ScientificMaterial,
    Statuses, TrainingCategory, TrainingCenter, TrainingProgram, TrainingProgramVersion,
)
from ..resources import RESOURCES


def snapshot(data: dict) -> dict:
    result = {}
    for key, value in data.items():
        if isinstance(value, models.Model):
            result[key] = str(value)
        elif isinstance(value, (date, datetime)):
            result[key] = value.isoformat()
        elif isinstance(value, Decimal):
            result[key] = str(value)
        elif isinstance(value, list):
            result[key] = [str(item) for item in value]
        elif isinstance(value, bool) or value is None or isinstance(value, (int, float, str)):
            result[key] = value
        else:
            result[key] = str(value)
    return result


def snapshot_program(program, reason: str, actor=None):
    if program.versions.filter(version_no=program.version_no).exists():
        return None
    version = TrainingProgramVersion.objects.create(
        program=program, version_no=program.version_no, change_reason=reason[:300],
        status=Statuses.APPROVED, name=program.name, description=program.description,
        objectives=program.objectives,
        allowed_delivery_type=program.allowed_delivery_type, suggested_days=program.suggested_days,
        suggested_hours=program.suggested_hours, recommended_capacity=program.recommended_capacity,
        pass_method=program.pass_method, min_attendance_percent=program.min_attendance_percent,
        pass_score=program.pass_score,
        created_by_name=(getattr(actor, 'display_name', '') or '')[:160],
    )
    version.material_versions.set(program.material_versions.all())
    return version


def program_requires_versioning(program) -> bool:
    """برنامج معتمد أو مرتبط بأي سجل آخر (تنفيذ، احتياج، خطة، عقد،
    مادة، مدرب، أو متطلب لبرنامج آخر) — تعديله ينتج إصدارًا جديدًا."""
    if program.status == Statuses.APPROVED:
        return True
    return any((
        program.events.exists(), program.needs.exists(),
        program.plan_items.exists(), program.contract_links.exists(),
        program.materials.exists(), program.trainers.exists(),
        program.required_by.exists(),
    ))


def _bump_program_version(program, reason: str, request):
    """يحفظ نسخة من تعريف البرنامج الحالي ويرفع رقم الإصدار — نفس قاعدة
    التعديل في ResourceUpdateView: snapshot ثم increment ثم مسودة إن كان معتمدًا."""
    if not program_requires_versioning(program):
        return
    snapshot_program(program, reason, request.user)
    program.version_no += 1
    if program.status == Statuses.APPROVED:
        program.status = Statuses.DRAFT
    program.save(update_fields=['version_no', 'status', 'updated_at'])


def get_resource(slug: str):
    resource = RESOURCES.get(slug)
    if not resource:
        raise PermissionDenied('الشاشة المطلوبة غير معروفة.')
    return resource


def display(value, kind='text') -> str:
    if value is None or value == '':
        return '—'
    if kind == 'date':
        return pdf_date(value) if hasattr(value, 'strftime') else str(value)
    if kind == 'datetime':
        return pdf_datetime(value)
    if kind == 'bool':
        return 'نعم' if value else 'لا'
    if kind == 'status':
        return getattr(value, 'get_status_display', lambda: str(value))()
    return str(value)


def model_options(field) -> list[dict]:
    if getattr(field, 'choices', None):
        return [{'value': value, 'label': label} for value, label in field.choices if value != '']
    if field.is_relation:
        model = field.related_model
        rows = model.objects.all()[:300]
        return [{'value': str(row.pk), 'label': str(row)} for row in rows]
    return []


class ResourceMixin:
    resource_slug = ''
    resource = None
    require_write = False
    fragment_template = ''

    def dispatch(self, request, *args, **kwargs):
        self.resource_slug = kwargs.get('slug', getattr(self, 'resource_slug', ''))
        self.resource = get_resource(self.resource_slug)
        if self.require_write:
            self.capability = self.resource.write_capability
            if self.fragment_template and is_modal_request(request):
                self.template_name = self.fragment_template
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            resource=self.resource,
            page_title=self.resource.title,
            page_subtitle=self.resource.description,
            page_icon=self.resource.icon,
            can_write=self.request.user.has_cap(self.resource.write_capability),
        )
        return context


def resource_row_actions(request, resource, obj):
    """إجراءات صف موحّدة لكل شاشات الموارد — التعديل يفتح نفس نموذج الصفحة كنافذة."""
    actions = []
    base = resource.slug.replace('-', '_')
    if resource.detail_enabled:
        actions.append({'label': 'عرض', 'icon': 'eye', 'tone': '',
                        'url': reverse(f'training:{base}_detail', args=[obj.pk])})
    if resource.slug == 'external-entities':
        actions.append({'label': 'أوامر الإسناد', 'icon': 'file', 'tone': '',
                        'url': f"{reverse('training:assignment_orders')}?entity={obj.pk}"})
    if request.user.has_cap(resource.write_capability):
        actions.append({'label': 'تعديل', 'icon': 'edit', 'tone': '',
                        'url': reverse(f'training:{base}_edit', args=[obj.pk]), 'modal': True})
        actions.append({'label': 'حذف', 'icon': 'trash', 'tone': 'danger',
                        'url': reverse(f'training:{base}_delete', args=[obj.pk])})
    return actions


class ModalFormMixin(CoreModalFormMixin):
    """ModalFormMixin العام مع قالب جزء نماذج التدريب الافتراضي."""

    fragment_template = 'training/partials/resource_form_fragment.html'


def with_param(url: str, name: str, value: str) -> str:
    sep = '&' if '?' in url else '?'
    return f'{url}{sep}{name}={quote(value, safe="")}'


def _sync_center_coordinators(center):
    """مسئولو المركز (أساسي وبديل) يُسجَّلون منسقين داخليين مرتبطين بالمركز.

    يُنشأ المنسق فقط إن كان رقم الملف يطابق موظفًا في SAP — بلا موظف لا هوية
    موثوقة، فيُتخطى بأمان. الربط بالمركز idempotent ولا يزيل روابط أخرى.
    """
    from accounts.models import Employee

    file_numbers = {str(num).strip() for num in
                    (center.manager_file_number, center.alternate_manager_file_number) if num}
    if not file_numbers:
        return
    employees = {emp.file_number: emp
                 for emp in Employee.objects.filter(file_number__in=file_numbers)}
    for file_number in file_numbers:
        emp = employees.get(file_number)
        if emp is None:
            continue
        coordinator, _created = Coordinator.objects.get_or_create(
            file_number=file_number,
            defaults={'full_name': emp.full_name, 'job_title': emp.job_title,
                      'coordination_type': NameOf.INTERNAL, 'is_active': True})
        coordinator.centers.add(center)


def locked_field_names(request, form) -> list[str]:
    """حقول مثبّتة عبر ?fix_<field>=<value> — تُعرض كحقول مخفية في نموذج النافذة."""
    names = []
    for name, field in form.fields.items():
        if f'fix_{name}' not in request.GET:
            continue
        if isinstance(field.widget, forms.SelectMultiple):
            continue
        names.append(name)
    return names


class ResourceListView(ResourceMixin, CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_default_size = 25
    table_max_export = 5000

    def get_base_queryset(self):
        return self.resource.queryset()

    @property
    def table_columns(self):
        return self.resource.columns

    @property
    def table_search_fields(self):
        return self.resource.search_fields

    @property
    def table_export_name(self):
        return self.resource.slug

    @property
    def table_export_title(self):
        return self.resource.title

    @property
    def table_audit_entity(self):
        return self.resource.model.__name__

    def get_column_options(self, column):
        if column.options:
            return column.options
        try:
            field = self.resource.model._meta.get_field(column.key)
        except Exception:
            return []
        return model_options(field)

    def get_row_url(self, obj):
        if not self.resource.detail_enabled:
            return ''
        return reverse(f'training:{self.resource.slug.replace("-", "_")}_detail', args=[obj.pk])

    def get_row_actions(self, obj):
        return resource_row_actions(self.request, self.resource, obj)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            create_url=reverse(f'training:{self.resource.slug.replace("-", "_")}_create'),
            can_create=self.request.user.has_cap(self.resource.write_capability),
        )
        return context


def category_form_class():
    """نموذج التصنيف: حد أقصى مستويين — الأب يجب أن يكون تصنيفًا رئيسيًا."""
    def extra_clean(form, data):
        parent = data.get('parent')
        if parent is not None and parent.pk == form.instance.pk:
            form.add_error('parent', 'لا يمكن أن يكون التصنيف أبًا لنفسه.')
            return
        if parent is not None and parent.parent_id:
            form.add_error('parent', 'الهيكل محدود بمستويين؛ اختر تصنيفًا رئيسيًا (بدون أب) فقط.')

    return build_model_form(
        TrainingCategory, ['name', 'parent', 'description', 'is_active'],
        extra_clean=extra_clean)


def _form_for_resource(resource):
    return build_resource_form(resource)


def _next_version_no(material) -> str:
    numbers = []
    for value in material.versions.values_list('version_no', flat=True):
        try:
            numbers.append(int(str(value).strip()))
        except (TypeError, ValueError):
            continue
    return str(max(numbers) + 1) if numbers else '1'


def _save_material_file_version(material, form, is_create):
    """يحفظ ملف الإصدار القادم من نموذج المادة: عند الإنشاء يُسجَّل إصدار أول
    تلقائيًا (مسودة)؛ عند التعديل يُحدَّث المسودة الحالية أو يُنشأ إصدار جديد
    حسب حالة آخر إصدار — وبيانات الإصدار إلزامية وقتها (تُفرض في الفورم)."""
    uploaded = form.cleaned_data.get('version_file')
    if not uploaded:
        return
    if is_create:
        MaterialVersion.objects.create(
            material=material, version_no=_next_version_no(material),
            issue_date=date.today(), file=uploaded,
            update_description=form.cleaned_data.get('version_note') or '',
            status=Statuses.DRAFT)
        return
    latest = material.versions.order_by('-issue_date', '-id').first()
    if latest is not None and latest.status == Statuses.DRAFT:
        latest.version_no = form.cleaned_data['version_no']
        latest.issue_date = form.cleaned_data['version_issue_date']
        latest.update_description = form.cleaned_data.get('version_note') or ''
        latest.file = uploaded
        latest.save()
    else:
        MaterialVersion.objects.create(
            material=material,
            version_no=form.cleaned_data['version_no'],
            issue_date=form.cleaned_data['version_issue_date'],
            file=uploaded,
            update_description=form.cleaned_data.get('version_note') or '',
            status=Statuses.DRAFT)


class ResourceFormMixin(ResourceMixin):
    """السلوك المشترك بين إضافة وتعديل أي مورد: النموذج المناسب ونمط النافذة."""

    require_write = True
    template_name = 'training/model_form.html'
    fragment_template = 'training/partials/resource_form_fragment.html'

    def get_form_class(self):
        if self.resource.slug == 'categories':
            return category_form_class()
        if self.resource.slug == 'centers':
            return TrainingCenterForm
        if self.resource.slug == 'equipment':
            return CenterEquipmentForm
        return build_resource_form(self.resource)

    def _modal_redirect(self, response):
        return modal_target(self.request, response.url)


class ResourceCreateView(ResourceFormMixin, CapabilityRequiredMixin, CreateView):
    def get_initial(self):
        initial = super().get_initial()
        for key, value in self.request.GET.items():
            if key.startswith('fix_'):
                initial[key[4:]] = value
        return initial

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        if self.resource.slug == 'centers':
            _sync_center_coordinators(self.object)
        if self.resource.slug == 'materials':
            _save_material_file_version(self.object, form, is_create=True)
        audit(actor=self.request.user, action='Create', module='training',
              entity=self.resource.model.__name__, entity_id=self.object.pk,
              details=f'{self.resource.title}: {self.object}', request=self.request,
              new_values=snapshot(form.cleaned_data))
        messages.success(self.request, f'تم حفظ {self.resource.singular}.')
        if is_modal_request(self.request):
            return JsonResponse({'ok': True, 'redirect': self._modal_redirect(response)})
        return response

    def get_success_url(self):
        return reverse(f'training:{self.resource.slug.replace("-", "_")}_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = context.get('form')
        context.update(page_title=f'إضافة {self.resource.singular}', page_subtitle=self.resource.description,
                       page_icon=self.resource.icon, back_url=reverse(
                           f'training:{self.resource.slug.replace("-", "_")}'),
                       modal=is_modal_request(self.request),
                       modal_next=modal_next(self.request),
                       locked_names=locked_field_names(self.request, form) if form is not None else [])
        return context


class ResourceUpdateView(ResourceFormMixin, CapabilityRequiredMixin, UpdateView):
    context_object_name = 'object'

    def get_queryset(self):
        return self.resource.queryset()

    def form_valid(self, form):
        if self.resource.slug == 'programs' and self.object.pk:
            current = TrainingProgram.objects.get(pk=self.object.pk)
            criteria = {'pass_method', 'pass_score', 'min_attendance_percent'}
            if criteria.intersection(form.changed_data) and current.events.filter(
                    status__in=[Statuses.IN_PROGRESS, Statuses.PENDING_RESULTS]).exists():
                form.add_error(None, 'توجد أحداث قيد التنفيذ أو مراجعة النتائج. لا يمكن تغيير شروط اجتيازها أثناء التنفيذ.')
                return self.form_invalid(form)
            if program_requires_versioning(current):
                reason = form.data.get('change_reason', '').strip()
                if not reason:
                    form.add_error(None, 'سبب التغيير مطلوب عند تعديل برنامج معتمد أو مرتبط بتنفيذ.')
                    return self.form_invalid(form)
                snapshot_program(current, reason, self.request.user)
                form.instance.version_no = current.version_no + 1
                if current.status == Statuses.APPROVED:
                    form.instance.status = Statuses.DRAFT
        response = super().form_valid(form)
        if self.resource.slug == 'centers':
            _sync_center_coordinators(self.object)
        if self.resource.slug == 'materials':
            _save_material_file_version(self.object, form, is_create=False)
        audit(actor=self.request.user, action='Update', module='training',
              entity=self.resource.model.__name__, entity_id=self.object.pk,
              details=f'{self.resource.title}: {self.object}', request=self.request,
              new_values=snapshot(form.cleaned_data))
        messages.success(self.request, f'تم تحديث {self.resource.singular}.')
        if is_modal_request(self.request):
            return JsonResponse({'ok': True, 'redirect': self._modal_redirect(response)})
        return response

    def get_success_url(self):
        url = reverse(f'training:{self.resource.slug.replace("-", "_")}_detail', args=[self.object.pk])
        # يحافظ على سياق الصفحة التي فُتح منها التعديل (مثل صفحة المركز)
        return with_param(url, 'from', safe_internal_url(self.request.GET.get('from'))) \
            if safe_internal_url(self.request.GET.get('from')) else url

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = context.get('form')
        context.update(page_title=f'تعديل {self.resource.singular}', page_subtitle=str(self.object),
                       page_icon=self.resource.icon,
                       back_url=reverse(f'training:{self.resource.slug.replace("-", "_")}_detail',
                                        args=[self.object.pk]),
                       modal=is_modal_request(self.request),
                       modal_next=modal_next(self.request),
                       locked_names=locked_field_names(self.request, form) if form is not None else [])
        if self.resource.slug == 'programs' and program_requires_versioning(self.object):
            context['show_change_reason'] = True
        return context


class ResourceDeleteView(ResourceMixin, CapabilityRequiredMixin, TemplateView):
    require_write = True
    template_name = 'training/confirm_action.html'

    def get_object(self):
        return get_object_or_404(self.resource.queryset(), pk=self.kwargs['pk'])

    def get_context_data(self, **kwargs):
        obj = self.get_object()
        list_url = reverse(f'training:{self.resource.slug.replace("-", "_")}')
        context = super().get_context_data(**kwargs)
        context.update(
            page_title=f'حذف {self.resource.singular}',
            page_subtitle=str(obj),
            page_icon='trash',
            message='سيتم حذف السجل نهائيًا. لا يمكن الحذف إذا كانت هناك سجلات مرتبطة به؛ استخدم الإيقاف بدلًا من ذلك.',
            back_url=reverse(f'training:{self.resource.slug.replace("-", "_")}_detail', args=[obj.pk]),
            button_label=f'حذف {self.resource.singular}', button_class='btn-danger',
            list_url=list_url,
        )
        return context

    def post(self, request, *args, **kwargs):
        obj = self.get_object()
        label = str(obj)
        pk = obj.pk
        list_url = reverse(f'training:{self.resource.slug.replace("-", "_")}')
        # العودة لسياق الفتح (مثل صفحة المركز) إن وُجد وإلا لشاشة القائمة
        list_url = safe_internal_url(request.GET.get('from')) or list_url
        try:
            obj.delete()
        except models.ProtectedError:
            messages.error(request, 'لا يمكن حذف هذا السجل لوجود سجلات مرتبطة به. أوقفه أو احذف السجلات المرتبطة أولًا.')
            return redirect(reverse(f'training:{self.resource.slug.replace("-", "_")}_detail',
                                    args=[pk]))
        audit(actor=request.user, action='Delete', module='training',
              entity=self.resource.model.__name__, entity_id=pk,
              details=f'{self.resource.title}: {label}', request=request, severity='warning')
        messages.success(request, f'تم حذف {self.resource.singular}.')
        return redirect(list_url)


VERSION_TABLE_PAGE_SIZES = (10, 25, 50, 100)


def _version_columns():
    return [
        Column('version_no', 'الإصدار', filter='text', sort_field='version_no'),
        Column('issue_date', 'تاريخ الإصدار', filter='none', sort_field='issue_date'),
        Column('update_description', 'وصف التحديث', filter='text'),
        Column('status', 'الحالة', filter='select', sort_field='status',
               options=[{'value': Statuses.DRAFT, 'label': 'مسودة'},
                        {'value': Statuses.APPROVED, 'label': 'معتمد'}]),
        Column('approved_by', 'المعتمد', filter='text'),
        Column('approved_date', 'تاريخ الاعتماد', filter='none', sort_field='approved_date'),
        Column('file', 'الملف', filter='none'),
        Column('ops', '', filter='none', exportable=False, align='center'),
    ]


def _versions_queryset(material, params):
    qs = material.versions.all()
    term = params.get('q', '').strip()
    if term:
        qs = qs.filter(Q(version_no__icontains=term)
                       | Q(update_description__icontains=term)
                       | Q(approved_by__icontains=term))
    for column in _version_columns():
        if column.filter == 'none':
            continue
        raw = params.get(f'f_{column.key}', '').strip()
        if not raw:
            continue
        lookup = column.key if column.filter == 'select' else f'{column.key}__icontains'
        qs = qs.filter(**{lookup: raw})
    return qs


def _versions_sorted(qs, params):
    key = params.get('sort', '').strip()
    column = next((c for c in _version_columns() if c.key == key and c.sort_field), None)
    if not column:
        return qs
    prefix = '-' if params.get('dir', 'asc') == 'desc' else ''
    return qs.order_by(f'{prefix}{column.sort_field}')


def _version_cell_text(version, column) -> str:
    if column.key == 'status':
        return version.get_status_display()
    if column.key in ('issue_date', 'approved_date'):
        value = getattr(version, column.key)
        return pdf_date(value)
    if column.key == 'file':
        return 'تحميل' if version.file else '—'
    value = getattr(version, column.key, '')
    return str(value) if value not in (None, '') else '—'


def _version_row_actions(request, version, can_manage):
    if not (can_manage and version.status == Statuses.DRAFT):
        return ''
    query = request.GET.copy()
    query['version'] = version.pk
    edit_url = html_escape(f'{request.path}?{query.urlencode()}')
    token = get_token(request)
    return mark_safe(
        '<div class="row-actions">'
        f'<a class="btn btn-sm btn-ghost" href="{edit_url}">{icon("edit")} تعديل</a>'
        '<form method="post">'
        f'<input type="hidden" name="csrfmiddlewaretoken" value="{token}">'
        '<input type="hidden" name="action" value="approve-version">'
        f'<input type="hidden" name="version" value="{version.pk}">'
        f'<button class="btn btn-sm btn-gold" type="submit">{icon("check")} اعتماد</button>'
        '</form></div>')


def _version_cells(request, version, can_manage):
    cells = []
    for column in _version_columns():
        if column.key == 'ops':
            cells.append({'key': 'ops', 'value': '', 'url': '', 'tone': '', 'sub': '',
                          'align': 'center',
                          'raw': _version_row_actions(request, version, can_manage)})
            continue
        cell = {'key': column.key, 'value': _version_cell_text(version, column),
                'url': '', 'tone': '', 'sub': '', 'align': column.align}
        if column.key == 'file' and version.file:
            cell['url'] = version.file.url
        cells.append(cell)
    return cells


def _versions_table_context(request, material, can_manage):
    """يبني نفس سياق partials/table.html الخاص بجداول القوائم حتى تحصل
    إصدارات المادة على بحث/فلاتر/ترتيب/ترقيم/تصدير/طباعة موحّدة."""
    params = request.GET
    columns = _version_columns()
    term = params.get('q', '').strip()
    sort_key = params.get('sort', '').strip()
    sort_dir = params.get('dir', 'asc')
    col_contexts = []
    active = 0
    for column in columns:
        value = params.get(f'f_{column.key}', '') if column.filter != 'none' else ''
        if value.strip():
            active += 1
        sorted_dir = sort_dir if sort_key == column.key and column.sort_field else ''
        col_contexts.append({
            'key': column.key, 'label': column.label, 'filter': column.filter,
            'options': column.options, 'value': value,
            'sortable': bool(column.sort_field), 'align': column.align,
            'sorted': sorted_dir,
            'next_dir': 'desc' if sorted_dir == 'asc' else 'asc',
        })
    try:
        size = int(params.get('size', ''))
    except (TypeError, ValueError):
        size = 0
    if size not in VERSION_TABLE_PAGE_SIZES:
        size = 25
    queryset = _versions_sorted(_versions_queryset(material, params), params)
    paginator = Paginator(queryset, size)
    page_obj = paginator.get_page(params.get('page'))
    has_criteria = bool(term) or active > 0
    return {
        'table_columns': col_contexts,
        'table_colspan': len(col_contexts),
        'table_rows': [
            {'obj': v, 'cells': _version_cells(request, v, can_manage),
             'url': '', 'actions': []}
            for v in page_obj.object_list
        ],
        'table_total': paginator.count,
        'page_obj': page_obj,
        'search_term': term,
        'sort_key': sort_key,
        'sort_dir': sort_dir,
        'table_size': size,
        'table_page_sizes': VERSION_TABLE_PAGE_SIZES,
        'table_filter_count': active,
        'table_has_criteria': has_criteria,
        'table_show_filters': active > 0,
        'table_extra_params': {},
    }


def _versions_export_data(material, params):
    queryset = _versions_sorted(_versions_queryset(material, params), params)
    columns = [c for c in _version_columns() if c.exportable]
    headers = [c.label for c in columns]
    return headers, [[_version_cell_text(v, c) for c in columns] for v in queryset]


def _versions_applied_filters(params):
    applied = []
    term = params.get('q', '').strip()
    if term:
        applied.append({'label': 'بحث', 'value': term})
    for column in _version_columns():
        if column.filter == 'none':
            continue
        raw = params.get(f'f_{column.key}', '').strip()
        if not raw:
            continue
        value = raw
        if column.filter == 'select':
            option = next((o for o in column.options
                           if str(o.get('value')).lower() == raw.lower()), None)
            if option:
                value = option.get('label', raw)
        applied.append({'label': column.label, 'value': value})
    return applied


class ResourceDetailView(ResourceMixin, CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/resource_detail.html'

    def get_object(self):
        return get_object_or_404(self.resource.queryset(), pk=self.kwargs['pk'])

    def detail_url(self, pk):
        return reverse(f'training:{self.resource.slug.replace("-", "_")}_detail', args=[pk])

    def get(self, request, *args, **kwargs):
        if self.resource.slug == 'materials':
            fmt = request.GET.get('export', '').lower()
            if fmt in ('pdf', 'xlsx', 'csv'):
                return self._render_versions_export(fmt)
        return super().get(request, *args, **kwargs)

    def _render_versions_export(self, fmt):
        obj = self.get_object()
        headers, data = _versions_export_data(obj, self.request.GET)
        total = len(data)
        audit(actor=self.request.user, action='MaterialVersionsExported',
              entity='MaterialVersion', details=f'{fmt} · {total} rows',
              request=self.request)
        filename = f'material-{obj.pk}-versions'
        title = f'إصدارات المادة: {obj.name}'
        if fmt == 'pdf':
            return pdf_response(
                filename=f'{filename}.pdf', title=title,
                filters=_versions_applied_filters(self.request.GET),
                wide=len(headers) > 5,
                sections=[{'table': {'headers': headers, 'rows': data,
                                     'footer': f'عدد الإصدارات: {total}'}}],
                generated_by=user_display_name(self.request.user))
        if fmt == 'xlsx':
            return export_xlsx(filename, title, headers, data)
        return export_csv(filename, headers, data)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        obj = self.get_object()
        details = [
            {'label': item.label, 'value': display(getattr(obj, item.attr), item.kind)}
            for item in self.resource.detail_fields
        ]
        # سياق العودة: ?from= صفحة فتح منها التفاصيل (مثل صفحة مركز أو قاعة)
        from_url = safe_internal_url(self.request.GET.get('from'))
        list_url = from_url or reverse(f'training:{self.resource.slug.replace("-", "_")}')
        delete_url = reverse(f'training:{self.resource.slug.replace("-", "_")}_delete', args=[obj.pk])
        edit_url = reverse(f'training:{self.resource.slug.replace("-", "_")}_edit', args=[obj.pk])
        if from_url:
            delete_url = with_param(delete_url, 'from', from_url)
            edit_url = with_param(edit_url, 'from', from_url)
        context.update(
            object=obj,
            details=details,
            list_url=list_url,
            back_label='رجوع' if from_url else 'القائمة',
            edit_url=edit_url
            if self.request.user.has_cap(self.resource.write_capability) else '',
            delete_url=delete_url
            if self.request.user.has_cap(self.resource.write_capability) else '',
            can_write=self.request.user.has_cap(self.resource.write_capability),
            page_title=f'{self.resource.singular}: {obj}',
        )
        if self.resource.slug == 'centers':
            tab = self.request.GET.get('tab', 'halls')
            context['active_tab'] = tab if tab in ('halls', 'equipment', 'needs') else 'halls'
        if self.resource.slug == 'programs':
            tab = self.request.GET.get('tab', 'jobs')
            context.update(
                active_tab=tab if tab in ('jobs', 'materials', 'events', 'versions') else 'jobs',
                can_approve=self.request.user.has_cap(Caps.TRAINING_APPROVE),
            )
        elif self.resource.slug == 'external-entities':
            context['orders_url'] = (
                f"{reverse('training:assignment_orders')}?entity={obj.pk}")
        elif self.resource.slug == 'materials':
            versions = list(obj.versions.select_related('material').order_by('-issue_date', '-id'))
            edit_id = self.request.GET.get('version')
            can_manage = self.request.user.has_cap(Caps.TRAINING_MASTERS)
            context.update(
                versions=versions,
                edit_version=next((item for item in versions if str(item.pk) == edit_id), None),
                can_manage_versions=can_manage,
                **_versions_table_context(self.request, obj, can_manage),
            )
        return context

    def post(self, request, *args, **kwargs):
        obj = self.get_object()
        action = request.POST.get('action', '')
        if self.resource.slug == 'programs':
            return self._post_program(request, obj, action)
        if self.resource.slug == 'materials':
            return self._post_material(request, obj, action)
        messages.error(request, 'إجراء غير معروف.')
        return redirect(self.detail_url(obj.pk))

    def _post_program(self, request, obj, action):
        if action == 'approve':
            if not request.user.has_cap(Caps.TRAINING_APPROVE):
                raise PermissionDenied('لا تملك صلاحية اعتماد البرامج.')
            if obj.status != Statuses.DRAFT:
                messages.error(request, 'لا يمكن اعتماد البرنامج في حالته الحالية.')
                return redirect(self.detail_url(obj.pk))
            if obj.pass_method != 'Attendance' and (obj.pass_score is None or not 0 <= obj.pass_score <= 100):
                messages.error(request, 'استكمل درجة النجاح في إعدادات البرنامج قبل الاعتماد.')
                return redirect(self.detail_url(obj.pk))
            obj.status = Statuses.APPROVED
            obj.save(update_fields=['status', 'updated_at'])
            snapshot_program(obj, 'اعتماد البرنامج', request.user)
            audit(actor=request.user, action='Approve', module='training',
                  entity='TrainingProgram', entity_id=obj.pk, details=str(obj), request=request)
            messages.success(request, 'تم اعتماد البرنامج وحفظ نسخة من تعريفه.')
        elif action == 'deactivate':
            if not request.user.has_cap(Caps.TRAINING_MASTERS):
                raise PermissionDenied('لا تملك صلاحية إيقاف البرامج.')
            if obj.status != Statuses.APPROVED:
                messages.error(request, 'يمكن إيقاف البرنامج المعتمد فقط.')
                return redirect(self.detail_url(obj.pk))
            obj.status = Statuses.INACTIVE
            obj.save(update_fields=['status', 'updated_at'])
            audit(actor=request.user, action='Deactivate', module='training',
                  entity='TrainingProgram', entity_id=obj.pk, details=str(obj), request=request)
            messages.success(request, 'تم إيقاف البرنامج.')
        elif action == 'unlink-job':
            if not request.user.has_cap(Caps.TRAINING_MASTERS):
                raise PermissionDenied('لا تملك صلاحية إدارة وظائف البرنامج.')
            job = get_object_or_404(JobTitle, pk=request.POST.get('job'))
            if obj.target_jobs.filter(pk=job.pk).exists():
                obj.target_jobs.remove(job)
                audit(actor=request.user, action='Unlink', module='training',
                      entity='TrainingProgram', entity_id=obj.pk,
                      details=f'إلغاء وظيفة مستهدفة: {job.name}', request=request)
                messages.success(request, f'تم إلغاء الوظيفة «{job.name}» من البرنامج.')
            else:
                messages.error(request, 'هذه الوظيفة غير مرتبطة بالبرنامج.')
        elif action == 'unlink-material':
            if not request.user.has_cap(Caps.TRAINING_MASTERS):
                raise PermissionDenied('لا تملك صلاحية إدارة مواد البرنامج.')
            material = get_object_or_404(ScientificMaterial, pk=request.POST.get('material'))
            pinned = list(obj.material_versions.filter(material=material))
            loose = material.programs.filter(pk=obj.pk).exists()
            if pinned or loose:
                obj.material_versions.remove(*pinned)
                material.programs.remove(obj)
                _bump_program_version(obj, f'إلغاء ربط مادة: {material.name}', request)
                audit(actor=request.user, action='Unlink', module='training',
                      entity='TrainingProgram', entity_id=obj.pk,
                      details=f'إلغاء مادة مرتبطة: {material.name}', request=request)
                messages.success(request, f'تم إلغاء المادة «{material.name}» من البرنامج.')
            else:
                messages.error(request, 'هذه المادة غير مرتبطة بالبرنامج.')
        else:
            messages.error(request, 'إجراء غير معروف.')
        return redirect(self.detail_url(obj.pk))

    def _post_material(self, request, obj, action):
        if not request.user.has_cap(Caps.TRAINING_MASTERS):
            raise PermissionDenied('لا تملك صلاحية إدارة إصدارات المواد.')
        if action == 'unlink-program':
            program = get_object_or_404(TrainingProgram, pk=request.POST.get('program'))
            linked = obj.programs.filter(pk=program.pk).exists()
            pinned = program.material_versions.filter(material=obj).exists()
            if linked or pinned:
                obj.programs.remove(program)
                program.material_versions.remove(*obj.versions.all())
                audit(actor=request.user, action='Unlink', module='training',
                      entity='ScientificMaterial', entity_id=obj.pk,
                      details=f'إلغاء ربط البرنامج: {program.name}', request=request)
                messages.success(request, f'تم إلغاء ربط البرنامج «{program.name}».')
            else:
                messages.error(request, 'هذا البرنامج غير مرتبط بالمادة.')
            return redirect(self.detail_url(obj.pk))
        if action == 'add-version':
            version_no = request.POST.get('version_no', '').strip()
            if not version_no:
                messages.error(request, 'رقم الإصدار مطلوب.')
                return redirect(self.detail_url(obj.pk))
            if obj.versions.filter(version_no=version_no).exists():
                messages.error(request, 'رقم الإصدار مستخدم بالفعل لهذه المادة.')
                return redirect(self.detail_url(obj.pk))
            file_error = upload_error(request.FILES.get('file'))
            if file_error:
                messages.error(request, file_error)
                return redirect(self.detail_url(obj.pk))
            version = MaterialVersion.objects.create(
                material=obj, version_no=version_no,
                issue_date=parse_date(request.POST.get('issue_date', '')) or date.today(),
                file=request.FILES.get('file') or None,
                update_description=request.POST.get('update_description', '').strip(),
                status=Statuses.DRAFT,
            )
            audit(actor=request.user, action='Create', module='training',
                  entity='MaterialVersion', entity_id=version.pk,
                  details=f'{obj.name} — إصدار {version_no}', request=request)
            messages.success(request, 'تمت إضافة الإصدار كمسودة.')
        elif action == 'update-version':
            version = get_object_or_404(obj.versions.all(), pk=request.POST.get('version'))
            if version.status == Statuses.APPROVED:
                messages.error(request, 'لا يمكن تعديل إصدار معتمد؛ أنشئ إصدارًا جديدًا.')
                return redirect(self.detail_url(obj.pk))
            version_no = request.POST.get('version_no', '').strip()
            if not version_no:
                messages.error(request, 'رقم الإصدار مطلوب.')
                return redirect(self.detail_url(obj.pk))
            if obj.versions.exclude(pk=version.pk).filter(version_no=version_no).exists():
                messages.error(request, 'رقم الإصدار مستخدم بالفعل لهذه المادة.')
                return redirect(self.detail_url(obj.pk))
            version.version_no = version_no
            version.issue_date = parse_date(request.POST.get('issue_date', '')) or version.issue_date
            version.update_description = request.POST.get('update_description', '').strip()
            if request.POST.get('remove_file'):
                version.file.delete(save=False)
            elif request.FILES.get('file'):
                file_error = upload_error(request.FILES['file'])
                if file_error:
                    messages.error(request, file_error)
                    return redirect(self.detail_url(obj.pk))
                version.file = request.FILES['file']
            version.save()
            audit(actor=request.user, action='Update', module='training',
                  entity='MaterialVersion', entity_id=version.pk, details=str(version), request=request)
            messages.success(request, 'تم تحديث الإصدار.')
        elif action == 'approve-version':
            version = get_object_or_404(obj.versions.all(), pk=request.POST.get('version'))
            if version.status == Statuses.APPROVED:
                messages.error(request, 'الإصدار معتمد بالفعل.')
                return redirect(self.detail_url(obj.pk))
            if not version.file:
                messages.error(request, 'لا يمكن اعتماد الإصدار بدون ملف الإصدار — أضف الملف أولًا.')
                return redirect(self.detail_url(obj.pk))
            version.status = Statuses.APPROVED
            version.approved_by = (request.user.display_name or request.user.username)[:160]
            version.approved_date = date.today()
            version.save(update_fields=['status', 'approved_by', 'approved_date', 'updated_at'])
            audit(actor=request.user, action='Approve', module='training',
                  entity='MaterialVersion', entity_id=version.pk, details=str(version), request=request)
            messages.success(request, 'تم اعتماد الإصدار.')
        else:
            messages.error(request, 'إجراء غير معروف.')
        return redirect(self.detail_url(obj.pk))


class MaterialLinkProgramsView(CapabilityRequiredMixin, View):
    """ربط مادة ببرامج تدريبية — نافذة اختيار متعدد من صفحة تفاصيل المادة."""

    capability = Caps.TRAINING_MASTERS
    fragment_template = 'training/partials/material_link_form.html'

    def dispatch(self, request, *args, **kwargs):
        self.material = get_object_or_404(
            ScientificMaterial.objects.select_related('category'), pk=kwargs['pk'])
        return super().dispatch(request, *args, **kwargs)

    def _detail_url(self):
        return reverse('training:materials_detail', args=[self.material.pk])

    def _context(self, form):
        return {
            'form': form,
            'modal': is_modal_request(self.request),
            'modal_next': modal_next(self.request),
            'page_title': 'ربط برامج تدريبية',
            'page_subtitle': self.material.name,
            'page_icon': 'link',
            'back_url': self._detail_url(),
            'locked_names': [],
            'has_options': material_program_options(self.material).exists(),
        }

    def get(self, request, *args, **kwargs):
        if not is_modal_request(request):
            return redirect(self._detail_url())
        return render(request, self.fragment_template,
                      self._context(MaterialProgramLinkForm(material=self.material)))

    def post(self, request, *args, **kwargs):
        form = MaterialProgramLinkForm(request.POST, material=self.material)
        if form.is_valid():
            programs = list(form.cleaned_data['programs'])
            self.material.programs.add(*programs)
            audit(actor=request.user, action='Link', module='training',
                  entity='ScientificMaterial', entity_id=self.material.pk,
                  details='ربط برامج: ' + '، '.join(p.name for p in programs),
                  request=request)
            messages.success(request, f'تم ربط {len(programs)} برنامج/برامج بالمادة.')
            return self._done()
        if is_modal_request(request):
            return render(request, self.fragment_template, self._context(form))
        messages.error(request, 'تعذر ربط البرامج — راجع الاختيار.')
        return redirect(self._detail_url())

    def _done(self):
        return modal_done(self.request, self._detail_url())


class MaterialProgramsView(CapabilityRequiredMixin, TableMixin):
    """جدول البرامج المرتبطة بمادة — مضمّن في صفحة التفاصيل عبر [data-embed].

    يعيد أعمدة وفلاتر وترتيب وترقيم وتصدير شاشة البرامج نفسها، مع عمود إجراءات
    لإلغاء الربط (POST على صفحة المادة). المعاملات معزولة في رابط الجدول فلا
    تتعارض مع معاملات جدول الإصدارات في نفس الصفحة.
    """

    capability = Caps.TRAINING_VIEW
    template_name = 'partials/table.html'
    context_object_name = 'objects'
    table_default_size = 10
    table_max_export = 5000

    def dispatch(self, request, *args, **kwargs):
        self.material = get_object_or_404(
            ScientificMaterial.objects.select_related('category'), pk=kwargs['pk'])
        return super().dispatch(request, *args, **kwargs)

    def get_base_queryset(self):
        # برنامج «مرتبط» بالمادة إما عبر علاقة programs أو لأنه ثبّت أحد
        # إصدارات المادة في material_versions — الاتحاد يمنع التكرار.
        pinned = TrainingProgram.objects.filter(material_versions__material=self.material)
        return (self.material.programs.all() | pinned).distinct()

    @property
    def table_columns(self):
        columns = [column for column in RESOURCES['programs'].columns
                   if column.key != 'actions']
        columns.append(Column('ops', '', filter='none', exportable=False, align='center'))
        return columns

    @property
    def table_search_fields(self):
        return RESOURCES['programs'].search_fields

    @property
    def table_export_name(self):
        return f'programs-material-{self.material.pk}'

    @property
    def table_export_title(self):
        return f'البرامج المرتبطة — {self.material.name}'

    @property
    def table_audit_entity(self):
        return 'TrainingProgram'

    def get_column_options(self, column):
        if column.options:
            return column.options
        try:
            field = TrainingProgram._meta.get_field(column.key)
        except Exception:
            return []
        return model_options(field)

    def get_row_url(self, obj):
        return reverse('training:programs_detail', args=[obj.pk])

    def get_row_cells(self, obj):
        cells = super().get_row_cells(obj)
        can_manage = self.request.user.has_cap(Caps.TRAINING_MASTERS)
        for cell in cells:
            if cell['key'] != 'ops':
                continue
            cell['value'] = ''
            cell['raw'] = self._unlink_html(obj) if can_manage else ''
        return cells

    def _unlink_html(self, program):
        detail_url = reverse('training:materials_detail', args=[self.material.pk])
        token = get_token(self.request)
        return mark_safe(
            f'<form class="dtable-form" method="post" action="{html_escape(detail_url)}" '
            'data-confirm="سيتم إلغاء ربط البرنامج بالمادة. متابعة؟">'
            f'<input type="hidden" name="csrfmiddlewaretoken" value="{token}">'
            '<input type="hidden" name="action" value="unlink-program">'
            f'<input type="hidden" name="program" value="{program.pk}">'
            f'<button class="icon-btn sm" type="submit" title="إلغاء الربط" aria-label="إلغاء الربط">'
            f'{icon("trash")}</button></form>')


class _ProgramEmbedView(CapabilityRequiredMixin, TableMixin):
    """أساس جداول صفحة تفاصيل البرنامج المضمّنة — كل جدول في رابط مستقل
    عبر [data-embed] حتى لا تتعارض معاملاته (بحث/فلاتر/ترتيب) مع باقي الجداول."""

    capability = Caps.TRAINING_VIEW
    template_name = 'partials/table.html'
    context_object_name = 'objects'
    table_default_size = 10
    table_max_export = 5000

    def dispatch(self, request, *args, **kwargs):
        self.program = get_object_or_404(
            TrainingProgram.objects.select_related('category'), pk=kwargs['pk'])
        return super().dispatch(request, *args, **kwargs)

    def program_detail_url(self):
        return reverse('training:programs_detail', args=[self.program.pk])

    def get_row_url(self, obj):
        return ''

    def _unlink_form(self, action, hidden_name, hidden_value, label='إلغاء الربط'):
        token = get_token(self.request)
        return mark_safe(
            f'<form class="dtable-form" method="post" action="{html_escape(self.program_detail_url())}" '
            f'data-confirm="سيتم إلغاء {label} من البرنامج. متابعة؟">'
            f'<input type="hidden" name="csrfmiddlewaretoken" value="{token}">'
            f'<input type="hidden" name="action" value="{action}">'
            f'<input type="hidden" name="{hidden_name}" value="{hidden_value}">'
            f'<button class="icon-btn sm" type="submit" title="{label}" aria-label="{label}">'
            f'{icon("trash")}</button></form>')


class ProgramJobsView(_ProgramEmbedView):
    """الوظائف المستهدفة للبرنامج — جدول مضمّن مع إلغاء ربط لكل صف."""

    @property
    def table_columns(self):
        return [
            Column('name', 'المسمى الوظيفي', sort_field='name'),
            Column('sap_code', 'كود SAP', filter='text', sort_field='sap_code',
                   export=lambda o: o.sap_code or '—'),
            Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
                   options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'غير نشط'}],
                   export=lambda o: 'نشط' if o.is_active else 'غير نشط'),
            Column('ops', '', filter='none', exportable=False, align='center'),
        ]

    @property
    def table_search_fields(self):
        return ['name', 'sap_code']

    @property
    def table_export_name(self):
        return f'program-{self.program.pk}-jobs'

    @property
    def table_export_title(self):
        return f'الوظائف المستهدفة — {self.program.name}'

    @property
    def table_audit_entity(self):
        return 'JobTitle'

    def get_base_queryset(self):
        return self.program.target_jobs.all()

    def get_row_cells(self, obj):
        cells = super().get_row_cells(obj)
        can_manage = self.request.user.has_cap(Caps.TRAINING_MASTERS)
        for cell in cells:
            if cell['key'] == 'ops':
                cell['value'] = ''
                cell['raw'] = (self._unlink_form('unlink-job', 'job', obj.pk, 'إلغاء الوظيفة')
                               if can_manage else '')
        return cells


class ProgramMaterialsView(_ProgramEmbedView):
    """المواد المرتبطة بالبرنامج — اتحاد المادتين: إصدارات مثبّتة في
    material_versions + مواد مرتبطة مباشرة عبر programs. إلغاء الربط يشيل
    العلاقتين معًا (نفس منطق الجهة المقابلة)."""

    @property
    def table_columns(self):
        return [
            Column('name', 'المادة', sort_field='name',
                   url=lambda o: reverse('training:materials_detail', args=[o.pk])),
            Column('category', 'التصنيف', filter='select', filter_field='category_id',
                   cast='int', sort_field='category__name',
                   export=lambda o: o.category.name if o.category else '—'),
            Column('versions', 'الإصدارات المثبتة', filter='none', align='center',
                   export=lambda o: '، '.join(
                       v.version_no for v in o.versions.filter(
                           program_links=self.program))),
            Column('ops', '', filter='none', exportable=False, align='center'),
        ]

    @property
    def table_search_fields(self):
        return ['name', 'description']

    @property
    def table_export_name(self):
        return f'program-{self.program.pk}-materials'

    @property
    def table_export_title(self):
        return f'المواد العلمية — {self.program.name}'

    @property
    def table_audit_entity(self):
        return 'ScientificMaterial'

    def get_base_queryset(self):
        return (ScientificMaterial.objects
                .filter(Q(pk__in=self.program.materials.values('pk'))
                        | Q(versions__in=self.program.material_versions.all()))
                .distinct()
                .select_related('category')
                .prefetch_related('versions'))

    def get_column_options(self, column):
        if column.key == 'category':
            return model_options(ScientificMaterial._meta.get_field('category'))
        return column.options

    def get_row_cells(self, obj):
        cells = super().get_row_cells(obj)
        can_manage = self.request.user.has_cap(Caps.TRAINING_MASTERS)
        for cell in cells:
            if cell['key'] == 'versions':
                pinned = [v.version_no for v in obj.versions.filter(
                    program_links=self.program)]
                cell['value'] = '، '.join(pinned) if pinned else 'ربط مباشر'
            if cell['key'] == 'ops':
                cell['value'] = ''
                cell['raw'] = (self._unlink_form('unlink-material', 'material', obj.pk, 'إلغاء المادة')
                               if can_manage else '')
        return cells


class ProgramEventsView(_ProgramEmbedView):
    """الأحداث المنفذة للبرنامج — جدول مضمّن للعرض والانتقال لصفحة الحدث."""

    @property
    def table_columns(self):
        return [
            Column('name', 'الحدث', sort_field='name',
                   url=lambda o: reverse('training:event_detail', args=[o.pk])),
            Column('period', 'الفترة', filter='none',
                   export=lambda o: ' — '.join(
                       pdf_date(d) for d in (o.start_date, o.end_date) if d)),
            Column('total_capacity', 'السعة', filter='none', align='end',
                   export=lambda o: o.total_capacity),
            Column('status_label', 'الحالة', filter='select', filter_field='status',
                   sort_field='status',
                   export=lambda o: o.status_label),
        ]

    @property
    def table_search_fields(self):
        return ['name', 'code']

    @property
    def table_export_name(self):
        return f'program-{self.program.pk}-events'

    @property
    def table_export_title(self):
        return f'الأحداث المنفذة — {self.program.name}'

    @property
    def table_audit_entity(self):
        return 'TrainingEvent'

    def get_base_queryset(self):
        return self.program.events.all()

    def get_column_options(self, column):
        if column.key == 'status_label':
            return [{'value': v, 'label': l} for v, l in EVENT_STATUS_CHOICES]
        return column.options


class ProgramVersionsView(_ProgramEmbedView):
    """سجل إصدارات تعريف البرنامج — جدول مضمّن للعرض فقط."""

    @property
    def table_columns(self):
        return [
            Column('version_no', 'الإصدار', filter='none', align='end', sort_field='version_no'),
            Column('issue_date', 'تاريخ الإصدار', filter='none', align='end', sort_field='issue_date',
                   export=lambda o: pdf_date(o.issue_date)),
            Column('change_reason', 'سبب التغيير', filter='text', sort_field='change_reason',
                   export=lambda o: o.change_reason or '—'),
            Column('status', 'الحالة', filter='select', sort_field='status',
                   export=lambda o: o.get_status_display()),
            Column('created_by_name', 'منشئ الإصدار', filter='text', sort_field='created_by_name',
                   export=lambda o: o.created_by_name or '—'),
        ]

    @property
    def table_search_fields(self):
        return ['change_reason', 'created_by_name']

    @property
    def table_export_name(self):
        return f'program-{self.program.pk}-versions'

    @property
    def table_export_title(self):
        return f'إصدارات البرنامج — {self.program.name}'

    @property
    def table_audit_entity(self):
        return 'TrainingProgramVersion'

    def get_base_queryset(self):
        return self.program.versions.all()

    def get_column_options(self, column):
        if column.key == 'status':
            return [{'value': v, 'label': l} for v, l in (
                (Statuses.DRAFT, 'مسودة'), (Statuses.APPROVED, 'معتمد'))]
        return column.options


class _ProgramLinkView(CapabilityRequiredMixin, View):
    """أساس نوافذ ربط عناصر بالبرنامج — نفس نمط MaterialLinkProgramsView:
    جزء HTML فقط عبر ?modal=1، ورد JSON عند الإرسال من المودال."""

    capability = Caps.TRAINING_MASTERS
    fragment_template = 'training/partials/link_options_form.html'

    def dispatch(self, request, *args, **kwargs):
        self.program = get_object_or_404(
            TrainingProgram.objects.select_related('category'), pk=kwargs['pk'])
        return super().dispatch(request, *args, **kwargs)

    def program_detail_url(self):
        return reverse('training:programs_detail', args=[self.program.pk])

    def _context(self, form, **extra):
        return {
            'form': form,
            'modal': is_modal_request(self.request),
            'modal_next': modal_next(self.request),
            'page_title': extra.get('title', ''),
            'page_subtitle': self.program.name,
            'page_icon': 'link',
            'back_url': self.program_detail_url(),
            'locked_names': [],
            'has_options': extra.get('has_options', True),
            'empty_text': extra.get('empty_text', ''),
        }

    def get(self, request, *args, **kwargs):
        if not is_modal_request(request):
            return redirect(self.program_detail_url())
        return render(request, self.fragment_template,
                      self._context(self.get_form(), **self.get_options()))

    def post(self, request, *args, **kwargs):
        form = self.get_form(request.POST)
        if form.is_valid():
            self.apply_links(form)
            return self._done()
        if is_modal_request(request):
            return render(request, self.fragment_template,
                          self._context(form, **self.get_options()))
        messages.error(request, 'تعذر إتمام الربط — راجع الاختيار.')
        return redirect(self.program_detail_url())

    def get_form(self, data=None):
        raise NotImplementedError

    def get_options(self):
        return {}

    def apply_links(self, form):
        raise NotImplementedError

    def _done(self):
        return modal_done(self.request, self.program_detail_url())


class ProgramLinkJobsView(_ProgramLinkView):
    """ربط مسميات وظيفية بالبرنامج — نافذة اختيار متعدد."""

    def get_form(self, data=None):
        return ProgramJobLinkForm(data, program=self.program)

    def get_options(self):
        return {
            'title': 'ربط وظائف مستهدفة',
            'empty_text': 'لا توجد مسميات وظيفية نشطة غير مرتبطة بالبرنامج حاليًا.',
            'has_options': JobTitle.objects.filter(is_active=True)
                .exclude(pk__in=self.program.target_jobs.values('pk')).exists(),
        }

    def apply_links(self, form):
        jobs = list(form.cleaned_data['jobs'])
        self.program.target_jobs.add(*jobs)
        audit(actor=self.request.user, action='Link', module='training',
              entity='TrainingProgram', entity_id=self.program.pk,
              details='ربط وظائف: ' + '، '.join(j.name for j in jobs),
              request=self.request)
        messages.success(self.request, f'تم ربط {len(jobs)} وظيفة/وظائف بالبرنامج.')


class ProgramLinkMaterialsView(_ProgramLinkView):
    """تثبيت إصدارات مواد بالبرنامج — نافذة اختيار متعدد."""

    def get_form(self, data=None):
        return ProgramMaterialLinkForm(data, program=self.program)

    def get_options(self):
        return {
            'title': 'ربط مواد علمية',
            'empty_text': 'لا توجد إصدارات مواد مؤهلة غير مرتبطة بالبرنامج حاليًا.',
            'has_options': program_material_options(self.program).exists(),
        }

    def apply_links(self, form):
        versions = list(form.cleaned_data['versions'])
        self.program.material_versions.add(*versions)
        _bump_program_version(self.program, 'ربط مواد علمية', self.request)
        audit(actor=self.request.user, action='Link', module='training',
              entity='TrainingProgram', entity_id=self.program.pk,
              details='تثبيت مواد: ' + '، '.join(str(v) for v in versions),
              request=self.request)
        messages.success(self.request, f'تم تثبيت {len(versions)} إصدار/إصدارات للمواد بالبرنامج.')


class HallScheduleView(CapabilityRequiredMixin, TemplateView):
    """جدول القاعات: صف لكل قاعة وأعمدة لأيام الشهر — الحجوزات تُشتق تلقائيًا
    من أيام وجلسات مجموعات الأحداث المرتبطة بالقاعة."""
    capability = Caps.TRAINING_VIEW
    template_name = 'training/hall_schedule.html'
    export_formats = ('csv', 'xlsx', 'pdf')

    WEEKDAY_NAMES = ['السبت', 'الأحد', 'الاثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة']

    def get(self, request, *args, **kwargs):
        fmt = (request.GET.get('export') or '').lower()
        if fmt in self.export_formats:
            return self._export(fmt)
        return super().get(request, *args, **kwargs)

    def _period(self):
        """الشهر المطلوب وأيامه والمركز المحدد — مشترك بين العرض والتصدير."""
        today = date.today()
        try:
            year, month = (int(part) for part in
                           self.request.GET.get('month', '').split('-'))
            if not (1 <= month <= 12 and 2000 <= year <= 2100):
                raise ValueError
            first_day = date(year, month, 1)
        except (ValueError, TypeError):
            first_day = date(today.year, today.month, 1)

        _, last_num = monthrange(first_day.year, first_day.month)
        days = [date(first_day.year, first_day.month, day)
                for day in range(1, last_num + 1)]
        center_id = self.request.GET.get('center', '')
        return today, first_day, days, center_id if center_id.isdigit() else ''

    def _export(self, fmt):
        """تصدير حجوزات الشهر عبر تقرير «حجوزات مراكز التدريب» الجاهز."""
        _, first_day, days, center_id = self._period()
        params = {'from': first_day.isoformat(), 'to': days[-1].isoformat()}
        if center_id:
            params['centerId'] = center_id
        filters = ReportFilters(params)
        report = definition('hall-bookings')
        rows = build(self.request.user, 'hall-bookings', filters) or []
        columns = list(rows[0].keys()) if rows else []
        data = [[format_export(row.get(column)) for column in columns] for row in rows]
        base = f'hall-bookings-{first_day:%Y%m}'
        audit(actor=self.request.user, action='HallScheduleExported', module='training',
              entity='Report', entity_id='hall-bookings',
              details=f'{fmt} · {base} · {len(rows)} سجل', request=self.request)
        if fmt == 'pdf':
            return pdf_response(
                filename=f'{base}.pdf',
                title=report['title'],
                filters=resolve_filters(report, filters, self.request.user),
                wide=is_wide(columns),
                sections=[{'table': {'headers': columns, 'rows': data,
                                     'footer': f'عدد السجلات: {len(data)}'}}] if columns else [],
                record_count=len(rows),
                report_date=date.today().isoformat(),
                generated_by=user_display_name(self.request.user),
            )
        if fmt == 'xlsx':
            return export_xlsx(base, report['title'], columns, data)
        return export_csv(base, columns, data)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today, first_day, days, center_id = self._period()

        halls_qs = Hall.objects.select_related('center').order_by('center__name', 'name')
        if center_id:
            halls_qs = halls_qs.filter(center_id=int(center_id))
        halls = list(halls_qs)

        groups_qs = (EventGroup.objects
                     .filter(hall__in=halls)
                     .exclude(status=Statuses.CANCELLED)
                     .exclude(event__status=Statuses.CANCELLED)
                     .select_related('event', 'hall__center')
                     .prefetch_related('days__sessions'))
        groups_qs = groups_qs.filter(event__in=hall_schedule_events(self.request.user))

        cells = {}
        for group in groups_qs:
            for day in group.days.all():
                timed = [s for s in day.sessions.all() if s.start_time and s.end_time]
                times = (f'{min(s.start_time for s in timed):%H:%M}–'
                         f'{max(s.end_time for s in timed):%H:%M}') if timed else ''
                cells.setdefault((group.hall_id, day.date), []).append({
                    'group': group.name,
                    'event_code': group.event.code,
                    'event_name': group.event.name,
                    'times': times,
                    'url': f"{reverse('training:event_detail', args=[group.event_id])}?tab=schedule",
                })

        day_cols = []
        for day in days:
            label = self.WEEKDAY_NAMES[(day.weekday() + 2) % 7]
            day_cols.append({'date': day, 'label': label, 'day': day.day,
                             'today': day == today,
                             'weekend': label in ('الجمعة', 'السبت')})
        rows = []
        for hall in halls:
            rows.append({'hall': hall, 'cells': [
                {'is_today': day == today,
                 'is_weekend': self.WEEKDAY_NAMES[(day.weekday() + 2) % 7] in ('الجمعة', 'السبت'),
                 'bookings': cells.get((hall.pk, day), [])}
                for day in days]})

        month_label = f'{first_day:%B %Y}'
        prev_month = (date(first_day.year - 1, 12, 1) if first_day.month == 1
                      else date(first_day.year, first_day.month - 1, 1))
        next_month = (date(first_day.year + 1, 1, 1) if first_day.month == 12
                      else date(first_day.year, first_day.month + 1, 1))
        center_label = (TrainingCenter.objects.filter(pk=int(center_id))
                        .values_list('name', flat=True).first() if center_id else 'كل المراكز')
        export_query = {'month': f'{first_day:%Y-%m}'}
        if center_id:
            export_query['center'] = center_id

        context.update(
            page_title='جدول القاعات',
            page_subtitle='حجوزات القاعات مشتقة من أيام وجلسات مجموعات الأحداث.',
            page_icon='door',
            rows=rows, day_cols=day_cols,
            month_label=month_label,
            month_param=f'{first_day:%Y-%m}',
            prev_month=f'{prev_month:%Y-%m}', next_month=f'{next_month:%Y-%m}',
            centers=TrainingCenter.objects.order_by('name'),
            selected_center=center_id,
            center_label=center_label or 'كل المراكز',
            bookings_count=sum(len(cell['bookings']) for row in rows for cell in row['cells']),
            export_urls={fmt: f'?{urlencode({**export_query, "export": fmt})}'
                         for fmt in self.export_formats},
            is_current_month=(first_day.year, first_day.month) == (today.year, today.month),
        )
        return context


class CenterChildrenView(ResourceMixin, CapabilityRequiredMixin, TableMixin):
    """جدول فرعي مضمّن داخل صفحة المركز (قاعات/تجهيزات).

    يعيد نفس أعمدة وفلاتر وترتيب وترقيم شاشة المورد، مع حذف عمود المركز
    وحصر النتائج والتحرير داخل المركز المعروض. القالب المُعاد جزء HTML
    فقط يُحقن في الصفحة عبر [data-embed].
    """

    capability = Caps.TRAINING_VIEW
    template_name = 'partials/table.html'
    context_object_name = 'objects'
    table_default_size = 10
    table_max_export = 5000

    def get_center(self):
        if not hasattr(self, '_center'):
            self._center = get_object_or_404(TrainingCenter, pk=self.kwargs['center_pk'])
        return self._center

    def get_base_queryset(self):
        self._search_fields = [
            name for name in self.resource.search_fields if not name.startswith('center')
        ]
        return self.resource.queryset().filter(center=self.get_center())

    @property
    def table_search_fields(self):
        return getattr(self, '_search_fields', self.resource.search_fields)

    @property
    def table_columns(self):
        return [column for column in self.resource.columns if column.key != 'center']

    @property
    def table_export_name(self):
        return f'{self.resource.slug}-{self.get_center().pk}'

    @property
    def table_export_title(self):
        return f'{self.resource.title} — {self.get_center().name}'

    @property
    def table_audit_entity(self):
        return self.resource.model.__name__

    def get_column_options(self, column):
        if column.options:
            return column.options
        if column.key == 'hall':
            return [{'value': str(hall.pk), 'label': hall.name}
                    for hall in self.get_center().halls.order_by('name')]
        try:
            field = self.resource.model._meta.get_field(column.key)
        except Exception:
            return []
        return model_options(field)

    def parent_url(self):
        """صفحة السياق التي فُتح منها الجدول المضمّن — يُمرَّر ?from= لروابط التفاصيل."""
        return reverse('training:centers_detail', args=[self.get_center().pk])

    def get_row_url(self, obj):
        if not self.resource.detail_enabled:
            return ''
        url = reverse(f'training:{self.resource.slug.replace("-", "_")}_detail', args=[obj.pk])
        return with_param(url, 'from', self.parent_url())

    def get_row_actions(self, obj):
        actions = resource_row_actions(self.request, self.resource, obj)
        # التعديل من داخل صفحة المركز يثبّت حقل المركز — لا يمكن نقله لمركز آخر من هنا
        for action in actions:
            if not action.get('url'):
                continue
            if action.get('modal'):
                action['url'] += f"?fix_center={self.get_center().pk}"
            else:
                action['url'] = with_param(action['url'], 'from', self.parent_url())
        return actions


class HallEquipmentView(CenterChildrenView):
    """تجهيزات القاعة المضمّنة — نفس منطق الخادم الأصلي:
    تجهيزات القاعة نفسها + التجهيزات المشتركة بمركزها، بجدول مورد التجهيزات."""

    def get_hall(self):
        if not hasattr(self, '_hall'):
            self._hall = get_object_or_404(Hall.objects.select_related('center'), pk=self.kwargs['hall_pk'])
        return self._hall

    def parent_url(self):
        return reverse('training:halls_detail', args=[self.get_hall().pk])

    def get_center(self):
        return self.get_hall().center

    def get_base_queryset(self):
        self._search_fields = [
            name for name in self.resource.search_fields if not name.startswith('center')
        ]
        hall = self.get_hall()
        return (self.resource.queryset()
                .filter(Q(center=hall.center)
                        & (Q(hall=hall) | Q(placement_type=NameOf.SHARED))))

    @property
    def table_columns(self):
        return [column for column in self.resource.columns if column.key != 'center']

    @property
    def table_export_name(self):
        return f'{self.resource.slug}-hall-{self.get_hall().pk}'

    @property
    def table_export_title(self):
        return f'{self.resource.title} — {self.get_hall().name}'


_NEED_TONES = {
    CenterEquipmentNeed.STATUS_PENDING: 'muted',
    CenterEquipmentNeed.STATUS_PARTIAL: 'warn',
    CenterEquipmentNeed.STATUS_FULFILLED: 'ok',
}


class CenterNeedsView(CapabilityRequiredMixin, TableMixin):
    """احتياجات تجهيزات المركز — جدول مضمّن في تاب «الاحتياجات» بصفحة المركز.

    نفس بنية جداول المراكز الفرعية: بحث/فلاتر/ترقيم/تصدير عبر TableMixin،
    وإجراء «تسجيل توفير» يفتح نموذجًا منبثقًا يحدّث الرصيد والاحتياج معًا.
    """

    capability = Caps.TRAINING_VIEW
    template_name = 'partials/table.html'
    context_object_name = 'objects'
    table_default_size = 10
    table_max_export = 5000
    table_columns = [
        Column('equipment_type', 'التجهيز', filter='select', cast='int',
               sort_field='equipment_type__name', export=lambda o: o.equipment_type.name),
        Column('hall', 'القاعة', filter='select', filter_field='hall_id', cast='int',
               sort_field='hall__name',
               export=lambda o: o.hall.name if o.hall else 'مشترك بالمركز'),
        Column('requested_qty', 'الكمية المطلوب توفيرها', align='end', sort_field='requested_qty'),
        Column('fulfilled_qty', 'تم توفيره', align='end', sort_field='fulfilled_qty'),
        Column('remaining', 'المتبقي مطلوبًا', filter='none', align='end', export=lambda o: o.remaining_qty),
        Column('status', 'الحالة', filter='select', sort_field='status',
               export=lambda o: o.get_status_display(),
               tone=lambda o: _NEED_TONES.get(o.status, 'muted')),
        Column('notes', 'ملاحظات', filter='none'),
        Column('actions', '', filter='none', exportable=False),
    ]
    table_search_fields = ['equipment_type__name', 'hall__name', 'notes']
    table_export_name = 'center-equipment-needs'
    table_audit_entity = 'CenterEquipmentNeed'

    def get_center(self):
        if not hasattr(self, '_center'):
            self._center = get_object_or_404(TrainingCenter, pk=self.kwargs['center_pk'])
        return self._center

    def get_base_queryset(self):
        return (CenterEquipmentNeed.objects
                .filter(center=self.get_center())
                .select_related('equipment_type', 'hall'))

    @property
    def table_export_title(self):
        return f'المطلوب توفيره — {self.get_center().name}'

    def get_column_options(self, column):
        if column.key == 'equipment_type':
            return [{'value': str(item.pk), 'label': item.name}
                    for item in EquipmentType.objects.filter(is_active=True).order_by('name')]
        if column.key == 'hall':
            return [{'value': str(hall.pk), 'label': hall.name}
                    for hall in self.get_center().halls.order_by('name')]
        if column.key == 'status':
            return [{'value': value, 'label': label}
                    for value, label in CenterEquipmentNeed.STATUS_CHOICES]
        return []

    def get_row_actions(self, obj):
        actions = []
        if obj.remaining_qty > 0 and self.request.user.has_cap(Caps.TRAINING_MASTERS):
            actions.append({'label': 'تسجيل توفير', 'icon': 'upload', 'tone': 'ok',
                            'modal': True,
                            'url': reverse('training:center_need_fulfill', args=[obj.pk])})
        return actions


class CenterNeedCreateView(CapabilityRequiredMixin, CreateView):
    """تسجيل احتياج تجهيز من صفحة المركز — كنافذة (?modal=1) أو صفحة كاملة."""

    model = CenterEquipmentNeed
    form_class = CenterEquipmentNeedForm
    capability = Caps.TRAINING_MASTERS
    template_name = 'training/model_form.html'
    fragment_template = 'training/partials/resource_form_fragment.html'

    def dispatch(self, request, *args, **kwargs):
        self.center = get_object_or_404(TrainingCenter, pk=kwargs['center_pk'])
        if is_modal_request(request):
            self.template_name = self.fragment_template
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['center'] = self.center
        return kwargs

    def form_valid(self, form):
        form.instance.center = self.center
        form.instance.created_by = self.request.user
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Create', module='training',
              entity=CenterEquipmentNeed.__name__, entity_id=self.object.pk,
              details=f'احتياج تجهيز: {self.object}', request=self.request,
              new_values=snapshot(form.cleaned_data))
        messages.success(self.request, 'تم تسجيل الاحتياج.')
        if is_modal_request(self.request):
            return JsonResponse({'ok': True, 'redirect': modal_target(self.request, response.url)})
        return response

    def get_success_url(self):
        return f"{reverse('training:centers_detail', args=[self.center.pk])}?tab=needs"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تسجيل مطلوب توفير', page_subtitle=self.center.name,
                       page_icon='inbox', back_url=self.get_success_url(),
                       modal=is_modal_request(self.request),
                       modal_next=modal_next(self.request), locked_names=[])
        return context


class CenterNeedFulfillView(CapabilityRequiredMixin, View):
    """تسجيل كمية موفَّرة من احتياج — يحدّث رصيد CenterEquipment والاحتياج ذرّيًا.

    كل توفير يُضاف إلى رصيد التجهيز في نفس موقع الاحتياج (قاعة محددة أو مشترك)،
    ويُخصم من الكمية المطلوبة حتى يكتمل الاحتياج. لا يمكن تجاوز المتبقي.
    """

    capability = Caps.TRAINING_MASTERS
    fragment_template = 'training/partials/resource_form_fragment.html'

    @cached_property
    def need(self):
        # يُجلب كسولًا بعد اجتياز فحص الصلاحية في dispatch —
        # حتى لا يكشف 404 عن وجود الكائن لزائر غير مخوّل.
        return get_object_or_404(
            CenterEquipmentNeed.objects.select_related('center', 'equipment_type', 'hall'),
            pk=self.kwargs['pk'])

    def _center_url(self):
        return f"{reverse('training:centers_detail', args=[self.need.center_id])}?tab=needs"

    def _context(self, form):
        return {
            'form': form,
            'modal': is_modal_request(self.request),
            'modal_next': modal_next(self.request),
            'page_title': f'تسجيل توفير — {self.need.equipment_type.name}',
            'page_subtitle': (f'{self.need.center.name} · المطلوب {self.need.requested_qty} · '
                              f'المتبقي {self.need.remaining_qty}'),
            'page_icon': 'upload',
            'back_url': self._center_url(),
            'locked_names': [],
        }

    def get(self, request, *args, **kwargs):
        if not is_modal_request(request):
            return redirect(self._center_url())
        return render(request, self.fragment_template,
                      self._context(CenterEquipmentNeedFulfillForm(need=self.need)))

    def post(self, request, *args, **kwargs):
        form = CenterEquipmentNeedFulfillForm(request.POST, need=self.need)
        if form.is_valid():
            qty = form.cleaned_data['qty']
            with transaction.atomic():
                # إعادة قراءة under lock — توفيران متزامنان قد يغيّران المتبقي
                need = (CenterEquipmentNeed.objects.select_for_update()
                        .select_related('center', 'equipment_type')
                        .get(pk=self.need.pk))
                if qty > need.remaining_qty:
                    form.add_error('qty',
                                   f'الكمية تتجاوز المتبقي من الاحتياج ({need.remaining_qty}).')
                else:
                    self._apply_supply(need, qty)
                    self.need = need
            if form.is_valid():
                audit(actor=request.user, action='Update', module='training',
                      entity=CenterEquipmentNeed.__name__, entity_id=need.pk,
                      details=f'توفير {qty} من «{need.equipment_type.name}» — المتبقي {need.remaining_qty}',
                      request=request,
                      new_values={'fulfilled_qty': need.fulfilled_qty, 'status': need.status})
                messages.success(request,
                                 f'تم تسجيل توفير {qty} — المتبقي من الاحتياج {need.remaining_qty}.')
                return self._done()
        if is_modal_request(request):
            return render(request, self.fragment_template, self._context(form))
        messages.error(request, 'تعذر تسجيل التوفير — راجع الكمية المدخلة.')
        return redirect(self._center_url())

    @staticmethod
    def _apply_supply(need, qty):
        """يضيف الكمية الموفَّرة إلى رصيد التجهيز في موقع الاحتياج ويحدّث حالة الاحتياج."""
        equipment, _created = CenterEquipment.objects.select_for_update().get_or_create(
            center=need.center, equipment_type=need.equipment_type, hall=need.hall,
            defaults={'placement_type': NameOf.HALL if need.hall_id else NameOf.SHARED,
                      'mobility_type': NameOf.MOVABLE,
                      'total_qty': 0, 'usable_qty': 0, 'status': Statuses.AVAILABLE})
        equipment.total_qty += qty
        # الكمية الواردة صالحة للاستخدام ما لم يكن سجل التجهيز موقوفًا/في صيانة
        if equipment.status == Statuses.AVAILABLE:
            equipment.usable_qty += qty
        equipment.save(update_fields=['total_qty', 'usable_qty', 'updated_at'])
        need.fulfilled_qty += qty
        need.status = (CenterEquipmentNeed.STATUS_FULFILLED
                       if need.fulfilled_qty >= need.requested_qty
                       else CenterEquipmentNeed.STATUS_PARTIAL)
        need.save(update_fields=['fulfilled_qty', 'status', 'updated_at'])

    def _done(self):
        return modal_done(self.request, self._center_url())
