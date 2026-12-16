from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import CreateView, TemplateView, UpdateView, View

from accounts.models import Employee
from accounts.permissions import Caps, CapabilityRequiredMixin
from core.services import audit
from core.table import Column, TableMixin

from ..access import scope_codes
from ..forms import build_model_form
from .masters import ModalFormMixin
from ..models import (
    Certificate, EventGroup, ExternalTrainingRequest, GroupTargetAllocation,
    IndividualTrainingRequest, Nomination, SapTransferLog, Statuses, TrainingEvent, TrainingResult,
)

REGISTRATION_EVENT_EXCLUDED = {Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.RETURNED,
                               Statuses.CANCELLED, Statuses.CLOSED}


def _scope_rows(queryset, user, field='org_unit_code'):
    """يحصر صفوف السجل في نطاق المستخدم التنظيمي."""
    if user.is_global:
        return queryset
    codes = scope_codes(user)
    if codes is None:
        return queryset
    return queryset.filter(**{f'{field}__in': codes})


def _employee_snapshot(file_number, fallback_name=''):
    """بيانات الموظف من دليل SAP، مع السماح باسم مدخل لموظف غير مسجّل."""
    file_number = (file_number or '').strip()
    employee = Employee.objects.filter(file_number=file_number).first()
    if employee:
        return {
            'employee_file_number': employee.file_number,
            'employee_name': employee.full_name,
            'job_title': employee.job_title or '',
            'org_unit_code': employee.org_unit_code or '',
            'org_unit_name': employee.org_unit_name or '',
        }
    return {
        'employee_file_number': file_number,
        'employee_name': (fallback_name or '').strip(),
        'job_title': '',
        'org_unit_code': '',
        'org_unit_name': '',
    }


def _apply_employee_snapshot(instance, file_number, fallback_name=''):
    for field, value in _employee_snapshot(file_number, fallback_name).items():
        setattr(instance, field, value)
    return instance


def _clean_employee(form, data):
    file_number = (data.get('employee_file_number') or '').strip()
    name = (data.get('employee_name') or '').strip()
    if not file_number:
        form.add_error('employee_file_number', 'اختر الموظف من دليل SAP.')
    elif not name and not Employee.objects.filter(file_number=file_number).exists():
        form.add_error('employee_file_number', 'تعذر تحديد اسم الموظف؛ أعد اختياره من دليل SAP.')


def _clean_registration(form, data):
    _clean_employee(form, data)
    event = data.get('event')
    group = data.get('group')
    if not event:
        return
    if event.status in REGISTRATION_EVENT_EXCLUDED:
        form.add_error('event', 'لا يمكن التسجيل في حدث غير متاح للتسجيل.')
        return
    groups = event.groups.exclude(status=Statuses.CANCELLED)
    if group is None:
        if groups.count() == 1:
            group = groups.first()
            data['group'] = group
        else:
            form.add_error('group', 'حدد المجموعة التي سيُضاف إليها المشارك.')
            return
    if not groups.filter(pk=group.pk).exists():
        form.add_error('group', 'المجموعة المختارة لا تتبع الحدث المحدد.')
        return
    file_number = (data.get('employee_file_number') or '').strip()
    employee = Employee.objects.filter(file_number=file_number).first()
    if employee and employee.service_status and employee.service_status != 'Active':
        form.add_error('employee_file_number', 'لا يمكن إضافة موظف غير نشط.')
        return
    existing = Nomination.objects.filter(
        event=event, employee_file_number=file_number).first()
    if existing and existing.status not in {'Cancelled', 'Apology'}:
        form.add_error('employee_file_number', 'الموظف مضاف بالفعل إلى هذا الحدث.')
        return
    target_unit = (event.target_units.filter(org_unit_code=employee.org_unit_code).first()
                   if employee else None)
    quota_error = GroupTargetAllocation.quota_error(
        group, target_unit, exclude_nomination=existing.pk if existing else None)
    if quota_error:
        form.add_error('group', quota_error)


def _clean_external(form, data):
    _clean_employee(form, data)
    start, end = data.get('start_date'), data.get('end_date')
    if start and end and end < start:
        form.add_error('end_date', 'تاريخ الانتهاء قبل تاريخ البدء.')


class _EmployeePrefillMixin:
    """يملأ الموظف مسبقًا عند فتح شاشة التسجيل من سجل موظف محدد."""

    def get_initial(self):
        initial = super().get_initial()
        file_number = (self.request.GET.get('employee_file_number') or '').strip()
        if file_number:
            initial['employee_file_number'] = file_number
            employee = Employee.objects.filter(file_number=file_number).first()
            if employee:
                initial['employee_name'] = employee.full_name
        event_id = (self.request.GET.get('event') or '').strip()
        group_id = (self.request.GET.get('group') or '').strip()
        if event_id.isdigit():
            initial['event'] = int(event_id)
        if group_id.isdigit():
            initial['group'] = int(group_id)
        return initial


def _external_payload(row):
    return {
        'employee': row.employee_file_number,
        'program': row.course_name,
        'category': row.category.name if row.category else '',
        'provider': row.provider or '',
        'from': row.start_date.isoformat() if row.start_date else '',
        'to': row.end_date.isoformat() if row.end_date else '',
        'hours': str(row.duration_hours or ''),
        'location': row.location or '',
        'type': 'IndividualExternal',
    }


def _record_external_transfer(row):
    SapTransferLog.objects.get_or_create(
        source='ExternalTraining', source_id=row.pk,
        defaults={
            'external_training': row,
            'employee_file_number': row.employee_file_number,
            'program_name': row.course_name,
            'payload': _external_payload(row),
        })


def _sync_external_transfer(row):
    """يعكس آخر تعديل على سجل الترحيل ما دام لم يُرسل إلى SAP بعد."""
    log = SapTransferLog.objects.filter(
        source='ExternalTraining', source_id=row.pk).first()
    if log is None:
        _record_external_transfer(row)
    elif log.status == 'Pending':
        log.external_training = row
        log.employee_file_number = row.employee_file_number
        log.program_name = row.course_name
        log.payload = _external_payload(row)
        log.save(update_fields=['external_training', 'employee_file_number',
                                'program_name', 'payload'])


def _registration_fallback_url(request, event=None):
    """وجهة الرجوع الافتراضية بعد التسجيل المباشر — تاب المرشحين في الحدث."""
    if event is not None:
        return (f"{reverse('training:event_detail', args=[event.pk])}"
                '?tab=nominations&section=people')
    event_id = (request.GET.get('event') or request.POST.get('event') or '').strip()
    if event_id.isdigit():
        return (f"{reverse('training:event_detail', args=[int(event_id)])}"
                '?tab=nominations&section=people')
    return reverse('training:events')


class RegistrationCreateView(_EmployeePrefillMixin, ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_REGISTRATIONS
    model = IndividualTrainingRequest
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return build_model_form(
            IndividualTrainingRequest,
            ['employee_file_number', 'employee_name', 'event', 'group', 'justification'],
            extra_clean=_clean_registration,
        )

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields['employee_file_number'].label = 'الموظف'
        form.fields['employee_name'].required = False
        form.fields['justification'].label = 'ملاحظات'
        form.fields['event'].queryset = TrainingEvent.objects.exclude(
            status__in=REGISTRATION_EVENT_EXCLUDED).select_related('program').order_by('-start_date')
        form.fields['group'].queryset = EventGroup.objects.exclude(
            status=Statuses.CANCELLED).select_related('event').order_by('event__code', 'name')
        return form

    def form_valid(self, form):
        user = self.request.user
        _apply_employee_snapshot(
            form.instance,
            form.cleaned_data.get('employee_file_number'),
            form.cleaned_data.get('employee_name'),
        )
        form.instance.username = ''
        form.instance.created_by = user
        form.instance.status = Statuses.APPROVED
        form.instance.decision_by = user.username
        form.instance.decision_at = timezone.now()
        form.instance.decision_notes = 'تسجيل مباشر من شاشة تسجيل الدورات.'
        with transaction.atomic():
            response = super().form_valid(form)
            self._confirm_nomination()
        audit(actor=user, action='Register', module='training',
              entity='IndividualTrainingRequest', entity_id=self.object.pk,
              details=f'{self.object.code} · {self.object.employee_name}', request=self.request)
        messages.success(self.request, 'تم تسجيل الموظف في الدورة وإضافته إلى سجل تدريبه.')
        return response

    def _confirm_nomination(self):
        """إضافة المشارك إلى ترشيحات الحدث وتحديث أي ترشيح سابق بدل تجاهله."""
        event = self.object.event
        group = self.object.group
        if not group:
            return
        target_unit = event.target_units.filter(
            org_unit_code=self.object.org_unit_code).first()
        existing = Nomination.objects.filter(
            event=event, employee_file_number=self.object.employee_file_number).first()
        confirmed = group.nominations.filter(status='Confirmed')
        if existing:
            confirmed = confirmed.exclude(pk=existing.pk)
        status = 'Confirmed' if confirmed.count() < group.capacity else 'Waitlist'
        fields = {
            'group': group,
            'target_unit': target_unit,
            'employee_name': self.object.employee_name,
            'job_title': self.object.job_title,
            'org_unit_code': self.object.org_unit_code,
            'org_unit_name': self.object.org_unit_name,
            'status': status,
            'is_waitlist': status == 'Waitlist',
            'confirmed_at': timezone.now() if status == 'Confirmed' else None,
            'nominated_by': self.request.user.username,
        }
        if existing:
            for field, value in fields.items():
                setattr(existing, field, value)
            existing.save(update_fields=list(fields))
            nomination = existing
        else:
            nomination = Nomination.objects.create(
                event=event, employee_file_number=self.object.employee_file_number, **fields)
        self.object.nomination = nomination
        self.object.save(update_fields=['nomination'])
        if status == 'Waitlist':
            messages.info(self.request, 'سعة المجموعة مكتملة؛ أُضيف المشارك إلى قائمة الانتظار.')

    def get_success_url(self):
        target = self.request.POST.get('from') or self.request.GET.get('from')
        if target and url_has_allowed_host_and_scheme(
                target, allowed_hosts={self.request.get_host()},
                require_https=self.request.is_secure()):
            return target
        return _registration_fallback_url(self.request, getattr(self, 'object', None))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='تسجيل مشارك',
            page_subtitle='اختر الموظف من دليل SAP ثم الحدث والمجموعة',
            page_icon='usercheck',
            back_url=_registration_fallback_url(self.request),
        )
        return context


class MyTrainingsView(CapabilityRequiredMixin, TemplateView):
    """سجل الموظف التدريبي الشخصي — يعيد استخدام شاشة سجل الموظف."""

    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/my_trainings.html'

    def get_file_number(self):
        return self.request.user.employee_file_number or ''

    def get_context_data(self, **kwargs):
        context = _employee_record_context(self.get_file_number(), self.request)
        context.update(
            page_title='تدريباتي',
            page_subtitle='سجلك التدريبي: الدورات المسجلة والنتائج والدورات الخارجية',
            page_icon='award',
            is_self=True,
        )
        return context


class EmployeeRecordsView(CapabilityRequiredMixin, TemplateView):
    """بوابة سجل الموظف: بحث في SAP ثم فتح سجله التدريبي الكامل (تدريبات/نتائج/شهادات)."""

    capability = Caps.TRAINING_REGISTRATIONS
    template_name = 'training/employee_records.html'

    def get(self, request, *args, **kwargs):
        file_number = (request.GET.get('file_number') or '').strip()
        if file_number:
            employee = Employee.objects.filter(file_number=file_number).first()
            if not employee:
                messages.error(request, 'لا يوجد موظف بهذا الرقم في دليل الموظفين.')
            elif not request.user.in_org_scope(employee.org_unit_code):
                messages.error(request, 'هذا الموظف خارج نطاق صلاحيتك التنظيمية.')
            else:
                return redirect('training:employee_trainings', file_number=file_number)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='سجل الموظف',
            page_subtitle='ابحث عن موظف لعرض سجله التدريبي ونتائجه وشهاداته',
            page_icon='users',
            certificates_url=reverse('training:certificates'),
            verify_url=reverse('training:certificate_verify'),
        )
        return context


class EmployeeTrainingRecordView(CapabilityRequiredMixin, TemplateView):
    """سجل تدريب أي موظف — يُستخدم للموظفين خارج النظام الذين لا يملكون حسابًا."""

    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/my_trainings.html'

    def get_file_number(self):
        return self.kwargs['file_number']

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        file_number = kwargs.get('file_number', '')
        if file_number != (request.user.employee_file_number or ''):
            if not request.user.has_cap(Caps.TRAINING_REGISTRATIONS):
                raise PermissionDenied('لا تملك صلاحية عرض سجل تدريب هذا الموظف.')
            employee = Employee.objects.filter(file_number=file_number).first()
            if employee and not request.user.in_org_scope(employee.org_unit_code):
                raise PermissionDenied('هذا الموظف خارج نطاق صلاحيتك التنظيمية.')
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        file_number = self.get_file_number()
        context = _employee_record_context(file_number, self.request)
        employee_name = context.get('employee_name') or file_number
        is_self = file_number == (self.request.user.employee_file_number or '')
        context.update(
            page_title=f'سجل تدريب {employee_name}',
            page_subtitle='الدورات المسجلة والنتائج والدورات الخارجية',
            page_icon='award',
            is_self=is_self,
            back_url=(reverse('training:my_trainings') if is_self
                      else reverse('training:events')),
        )
        return context


def _employee_record_context(file_number, request):
    results = TrainingResult.objects.none()
    registrations = IndividualTrainingRequest.objects.none()
    external = ExternalTrainingRequest.objects.none()
    certificates = Certificate.objects.none()
    employee = None
    if file_number:
        employee = Employee.objects.filter(file_number=file_number).first()
        results = (TrainingResult.objects
                   .filter(employee_file_number=file_number, approved=True)
                   .select_related('event', 'event__program', 'group')
                   .order_by('-created_at')[:100])
        registrations = (IndividualTrainingRequest.objects
                         .filter(employee_file_number=file_number)
                         .exclude(status=Statuses.CANCELLED)
                         .select_related('event', 'event__program', 'group')
                         .order_by('-created_at')[:100])
        external = (ExternalTrainingRequest.objects
                    .filter(employee_file_number=file_number)
                    .exclude(status=Statuses.CANCELLED)
                    .select_related('category')
                    .order_by('-created_at')[:100])
        certificates = (Certificate.objects
                        .filter(employee_file_number=file_number)
                        .select_related('event')
                        .order_by('-issued_at')[:100])
    return {
        'file_number': file_number,
        'employee_name': employee.full_name if employee else '',
        'results': results,
        'registrations': registrations,
        'external_requests': external,
        'certificates': certificates,
        'can_manage': request.user.has_cap(Caps.TRAINING_REGISTRATIONS),
    }


class ExternalTrainingListView(CapabilityRequiredMixin, TableMixin):
    """الدورات التدريبية الخارجية — سجل مباشر يضاف إلى سجل تدريب الموظف."""

    capability = Caps.TRAINING_REGISTRATIONS
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'الدورات-التدريبية-الخارجية'
    table_export_title = 'الدورات التدريبية الخارجية'
    table_audit_entity = 'ExternalTrainingRequest'
    table_search_fields = ['code', 'employee_file_number', 'employee_name', 'course_name', 'provider']
    table_columns = [
        Column('employee_name', 'الموظف', sort_field='employee_name',
               sub=lambda o: o.employee_file_number),
        Column('course_name', 'الدورة/البرنامج', sort_field='course_name'),
        Column('provider', 'الجهة المقدّمة', filter_field='provider', sort_field='provider'),
        Column('category', 'التصنيف', filter='select', sort_field='category__name',
               export=lambda o: o.category.name),
        Column('period', 'الفترة', filter='none',
               export=lambda o: f'{o.start_date:%d/%m/%Y} — {o.end_date:%d/%m/%Y}'),
        Column('status', 'الحالة', filter='select', sort_field='status',
               export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        queryset = ExternalTrainingRequest.objects.select_related('category')
        return _scope_rows(queryset, self.request.user).order_by('-created_at')

    def get_row_actions(self, obj):
        actions = [
            {'label': 'عرض', 'icon': 'eye',
             'url': reverse('training:external_training_detail', args=[obj.pk])},
        ]
        user = self.request.user
        if (user.has_cap(Caps.TRAINING_REGISTRATIONS)
                and user.in_org_scope(obj.org_unit_code)
                and obj.status != Statuses.CANCELLED):
            actions.append({'label': 'تعديل', 'icon': 'edit', 'modal': True,
                            'url': reverse('training:external_training_edit', args=[obj.pk])})
        actions.append({'label': 'سجل الموظف', 'icon': 'user',
                        'url': reverse('training:employee_trainings', args=[obj.employee_file_number])})
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='التدريب خارج المنظمة',
            page_subtitle='سجّل دورة خارجية لموظف من دليل SAP مباشرة في سجل تدريبه',
            page_icon='award',
            create_url=reverse('training:external_training_create'),
            can_create=True,
            create_label='تسجيل دورة خارجية',
            create_modal_title='تسجيل دورة خارجية',
        )
        return context


class ExternalTrainingCreateView(_EmployeePrefillMixin, ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_REGISTRATIONS
    model = ExternalTrainingRequest
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return build_model_form(
            ExternalTrainingRequest,
            ['employee_file_number', 'employee_name', 'course_name', 'provider', 'category',
             'start_date', 'end_date', 'duration_hours', 'location', 'delivery_mode',
             'result', 'justification'],
            extra_clean=_clean_external,
        )

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields['employee_file_number'].label = 'الموظف'
        form.fields['employee_name'].required = False
        return form

    def form_valid(self, form):
        user = self.request.user
        _apply_employee_snapshot(
            form.instance,
            form.cleaned_data.get('employee_file_number'),
            form.cleaned_data.get('employee_name'),
        )
        form.instance.username = ''
        form.instance.created_by = user
        form.instance.status = Statuses.APPROVED
        form.instance.decision_by = user.username
        form.instance.decision_at = timezone.now()
        form.instance.decision_notes = 'تسجيل مباشر من شاشة الدورات الخارجية.'
        with transaction.atomic():
            response = super().form_valid(form)
            _record_external_transfer(self.object)
        audit(actor=user, action='Register', module='training',
              entity='ExternalTrainingRequest', entity_id=self.object.pk,
              details=f'{self.object.code} · {self.object.employee_name}', request=self.request)
        messages.success(self.request, 'تم تسجيل الدورة الخارجية في سجل تدريب الموظف.')
        return response

    def get_success_url(self):
        return reverse('training:external_registrations')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='تسجيل دورة تدريبية خارجية',
            page_subtitle='اختر الموظف من دليل SAP وأدخل بيانات الدورة',
            page_icon='award',
            back_url=reverse('training:external_registrations'),
        )
        return context


class _ExternalAccessMixin:
    """نطاق الوصول لسجل تدريب خارجي: المالك نفسه أو مسؤول تسجيلات ضمن نطاقه."""

    def get_external_row(self):
        row = get_object_or_404(
            ExternalTrainingRequest.objects.select_related('category'), pk=self.kwargs['pk'])
        user = self.request.user
        self.is_owner = row.employee_file_number == (user.employee_file_number or '')
        self.is_manager = (user.has_cap(Caps.TRAINING_REGISTRATIONS)
                           and user.in_org_scope(row.org_unit_code))
        if not (self.is_owner or self.is_manager):
            raise PermissionDenied('هذا السجل خارج نطاق صلاحيتك التنظيمية.')
        return row


class ExternalTrainingUpdateView(_ExternalAccessMixin,
                                 ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.TRAINING_REGISTRATIONS
    model = ExternalTrainingRequest
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return build_model_form(
            ExternalTrainingRequest,
            ['employee_file_number', 'employee_name', 'course_name', 'provider', 'category',
             'start_date', 'end_date', 'duration_hours', 'location', 'delivery_mode',
             'result', 'justification'],
            extra_clean=_clean_external,
        )

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields['employee_file_number'].label = 'الموظف'
        form.fields['employee_name'].required = False
        return form

    def get_object(self, queryset=None):
        row = self.get_external_row()
        if not self.is_manager:
            raise PermissionDenied('تعديل السجل متاح لمسؤول التدريب في نطاق الوحدة فقط.')
        if row.status == Statuses.CANCELLED:
            raise PermissionDenied('لا يمكن تعديل سجل ملغى.')
        return row

    def form_valid(self, form):
        user = self.request.user
        _apply_employee_snapshot(
            form.instance,
            form.cleaned_data.get('employee_file_number'),
            form.cleaned_data.get('employee_name'),
        )
        with transaction.atomic():
            response = super().form_valid(form)
            _sync_external_transfer(self.object)
        audit(actor=user, action='Update', module='training',
              entity='ExternalTrainingRequest', entity_id=self.object.pk,
              details=f'{self.object.code} · {self.object.employee_name}', request=self.request)
        messages.success(self.request, 'تم تحديث بيانات الدورة الخارجية.')
        return response

    def get_success_url(self):
        return reverse('training:external_training_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title=f'تعديل {self.object.code}',
            page_subtitle=self.object.course_name,
            page_icon='award',
            back_url=reverse('training:external_training_detail', args=[self.object.pk]),
        )
        return context


class ExternalTrainingCancelView(_ExternalAccessMixin, CapabilityRequiredMixin, View):
    any_capabilities = (Caps.TRAINING_REGISTRATIONS, Caps.TRAINING_SELF, Caps.TRAINING_VIEW)
    http_method_names = ['post']

    def post(self, request, pk):
        row = self.get_external_row()
        back = reverse('training:external_training_detail', args=[row.pk])
        if row.status == Statuses.CANCELLED:
            messages.info(request, 'السجل ملغى بالفعل.')
            return redirect(back)
        if self.is_owner and not self.is_manager and row.status == Statuses.APPROVED:
            # الموظف لا يلغي تسجيلًا معتمدًا إداريًا — يراجع مسؤول التسجيلات
            messages.error(request, 'لا يمكنك إلغاء سجل معتمد؛ راجع مسؤول التدريب.')
            return redirect(back)
        with transaction.atomic():
            row.status = Statuses.CANCELLED
            row.decision_by = request.user.username
            row.decision_at = timezone.now()
            row.decision_notes = (request.POST.get('reason') or '').strip()[:500] \
                or row.decision_notes
            row.save(update_fields=['status', 'decision_by', 'decision_at', 'decision_notes'])
            SapTransferLog.objects.filter(
                source='ExternalTraining', source_id=row.pk,
                status='Pending').update(status='Skipped')
        audit(actor=request.user, action='Cancel', module='training',
              entity='ExternalTrainingRequest', entity_id=row.pk,
              details=f'{row.code} · {row.employee_name}', request=request)
        messages.success(request, 'تم إلغاء تسجيل الدورة الخارجية.')
        return redirect(back)


class ExternalTrainingDetailView(_ExternalAccessMixin, CapabilityRequiredMixin, TemplateView):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/external_training_detail.html'

    def get_object(self):
        return self.get_external_row()

    def get_context_data(self, **kwargs):
        row = self.get_object()
        context = super().get_context_data(**kwargs)
        context.update(
            row=row,
            can_edit=self.is_manager and row.status != Statuses.CANCELLED,
            can_cancel=(row.status != Statuses.CANCELLED
                        and (self.is_manager
                             or (self.is_owner and row.status != Statuses.APPROVED))),
            page_title=f'{row.code} — {row.course_name}',
            page_subtitle=f'{row.employee_name} · {row.employee_file_number}',
            page_icon='award',
            back_url=reverse('training:external_registrations'),
        )
        return context
