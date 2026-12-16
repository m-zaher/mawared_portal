from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from accounts.models import OrgUnit
from accounts.permissions import Caps, CapabilityRequiredMixin
from core.modals import ModalFormMixin
from core.models import Announcement
from core.pdf import pdf_datetime, pdf_response
from core.services import audit
from core.table import Column, TableMixin
from workflow.models import Task

from .forms import RequestForm, RequestTypeForm
from .models import RequestHistory, RequestType, ServiceRequest
from .services import can_decide, can_view, close_request, decide_request, submit_request, withdraw_request


def _error_text(error: ValidationError) -> str:
    return ' '.join(error.messages) if error.messages else 'تعذر تنفيذ الإجراء.'


def _choice_options(choices):
    return [{'value': value, 'label': label} for value, label in choices]


class MyRequestsView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.REQUEST_SUBMIT
    template_name = 'selfservice/list.html'
    context_object_name = 'requests'
    table_export_name = 'طلباتي'
    table_export_title = 'طلبات الخدمات الذاتية'
    table_audit_entity = 'ServiceRequest'
    table_search_fields = ['number', 'subject']
    table_columns = [
        Column('number', 'رقم الطلب', align='end', sort_field='number',
               url=lambda r: reverse('selfservice:detail', args=[r.pk])),
        Column('subject', 'الموضوع', sort_field='subject'),
        Column('request_type', 'النوع', filter='select', filter_field='request_type_id', cast='int',
               sort_field='request_type__name', export=lambda r: r.request_type.name),
        Column('priority', 'الأولوية', filter='select', sort_field='priority',
               options=_choice_options(ServiceRequest.PRIORITY_CHOICES), export=lambda r: r.priority_label,
               tone=lambda r: r.priority_tone),
        Column('status', 'الحالة', filter='select', sort_field='status',
               options=_choice_options(ServiceRequest.STATUS_CHOICES), export=lambda r: r.status_label,
               tone=lambda r: r.status_tone),
        Column('submitted_at', 'تاريخ التقديم', filter='none', align='end', sort_field='submitted_at',
               export=lambda r: pdf_datetime(r.submitted_at)),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_row_actions(self, obj):
        return [{'label': 'عرض', 'icon': 'eye', 'tone': '',
                 'url': reverse('selfservice:detail', args=[obj.pk])}]

    def get_base_queryset(self):
        return (
            ServiceRequest.objects.filter(requester=self.request.user)
            .select_related('request_type', 'decided_by')
        )

    def get_column_options(self, column):
        if column.key == 'request_type':
            return [{'value': str(t.pk), 'label': t.name}
                    for t in RequestType.objects.filter(is_active=True).order_by('name')]
        return column.options

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='طلباتي', page_subtitle='متابعة طلبات الخدمات الذاتية وحالتها')
        return context


class ApprovalQueueView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.REQUEST_MANAGE
    template_name = 'selfservice/queue.html'
    context_object_name = 'requests'
    table_export_name = 'بانتظار-الاعتماد'
    table_export_title = 'الطلبات بانتظار الاعتماد'
    table_audit_entity = 'ServiceRequest'
    table_search_fields = ['number', 'subject', 'requester__full_name', 'requester__username']
    table_columns = [
        Column('number', 'رقم الطلب', align='end', sort_field='number',
               url=lambda r: reverse('selfservice:detail', args=[r.pk])),
        Column('subject', 'الموضوع', sort_field='subject'),
        Column('requester', 'مقدّم الطلب', filter_field=['requester__full_name', 'requester__username'],
               sort_field='requester__full_name', export=lambda r: r.requester.display_name),
        Column('org_unit', 'الوحدة', filter='select', filter_field='requester__org_unit_id', cast='int',
               sort_field='requester__org_unit__name',
               export=lambda r: r.requester.org_unit.name if r.requester.org_unit else ''),
        Column('priority', 'الأولوية', filter='select', sort_field='priority',
               options=_choice_options(ServiceRequest.PRIORITY_CHOICES), export=lambda r: r.priority_label,
               tone=lambda r: r.priority_tone),
        Column('submitted_at', 'تاريخ التقديم', filter='none', align='end', sort_field='submitted_at',
               export=lambda r: pdf_datetime(r.submitted_at)),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_row_actions(self, obj):
        return [{'label': 'مراجعة', 'icon': 'eye', 'tone': '',
                 'url': reverse('selfservice:detail', args=[obj.pk])}]

    def get_base_queryset(self):
        return (
            ServiceRequest.objects.pending_for(self.request.user)
            .select_related('request_type', 'requester', 'requester__org_unit')
        )

    def get_column_options(self, column):
        if column.key == 'org_unit':
            return [{'value': str(u.pk), 'label': u.name}
                    for u in OrgUnit.objects.filter(is_active=True).order_by('name')]
        return column.options

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='بانتظار الاعتماد', page_subtitle='الطلبات التي تنتظر قرارًا منك')
        return context


class RequestCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.REQUEST_SUBMIT
    model = ServiceRequest
    form_class = RequestForm
    template_name = 'selfservice/form.html'
    fragment_template = 'selfservice/partials/request_form_fragment.html'

    def form_valid(self, form):
        form.instance.requester = self.request.user
        response = super().form_valid(form)
        RequestHistory.objects.create(
            request=self.object, actor=self.request.user, action='تم إنشاء المسودة',
            from_status='', to_status=self.object.status,
        )
        audit(actor=self.request.user, action='RequestCreated', entity='ServiceRequest',
              entity_id=self.object.pk, request=self.request)
        if self.request.POST.get('action') == 'submit':
            submit_request(self.object, self.request.user, self.request)
            messages.success(self.request, f'تم تقديم الطلب {self.object.number} بنجاح.')
        else:
            messages.success(self.request, 'تم حفظ المسودة. يمكنك تقديمها من صفحة الطلب.')
        return response

    def get_success_url(self):
        return reverse('selfservice:detail', kwargs={'pk': self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تقديم طلب', page_subtitle='اختر نوع الطلب وأدخل تفاصيله')
        return context


class RequestUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.REQUEST_SUBMIT
    model = ServiceRequest
    form_class = RequestForm
    template_name = 'selfservice/form.html'
    fragment_template = 'selfservice/partials/request_form_fragment.html'

    def get_queryset(self):
        return ServiceRequest.objects.filter(requester=self.request.user, status__in=[
            ServiceRequest.DRAFT, ServiceRequest.RETURNED,
        ])

    def form_valid(self, form):
        response = super().form_valid(form)
        RequestHistory.objects.create(
            request=self.object, actor=self.request.user, action='تم تعديل الطلب',
            from_status=self.object.status, to_status=self.object.status,
        )
        audit(actor=self.request.user, action='RequestUpdated', entity='ServiceRequest',
              entity_id=self.object.pk, request=self.request)
        if self.request.POST.get('action') == 'submit':
            submit_request(self.object, self.request.user, self.request)
            messages.success(self.request, f'تم تقديم الطلب {self.object.number} للاعتماد.')
        else:
            messages.success(self.request, 'تم تحديث الطلب.')
        return response

    def get_success_url(self):
        return reverse('selfservice:detail', kwargs={'pk': self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تعديل الطلب', page_subtitle=self.object.number)
        return context


class RequestDetailView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL
    template_name = 'selfservice/detail.html'

    def get(self, request, pk):
        request_obj = get_object_or_404(
            ServiceRequest.objects.select_related('request_type', 'requester', 'requester__org_unit', 'decided_by'),
            pk=pk,
        )
        if not can_view(request.user, request_obj):
            raise PermissionDenied('لا تملك صلاحية عرض هذا الطلب.')

        history = request_obj.history.select_related('actor')
        tasks = Task.objects.for_entity('ServiceRequest', request_obj.pk).select_related('assignee')
        return render(request, self.template_name, {
            'req': request_obj,
            'history': history,
            'tasks': tasks,
            'can_decide': can_decide(request.user, request_obj),
            'can_edit': request_obj.is_editable and request_obj.requester_id == request.user.id,
            'can_submit': request_obj.is_editable and request_obj.requester_id == request.user.id
            and request.user.has_cap(Caps.REQUEST_SUBMIT),
            'can_close': request_obj.status == ServiceRequest.APPROVED
            and request_obj.requester_id == request.user.id,
            'can_withdraw': request_obj.status in {ServiceRequest.DRAFT, ServiceRequest.SUBMITTED}
            and request_obj.requester_id == request.user.id,
            'page_title': f'الطلب {request_obj.number}',
            'page_subtitle': request_obj.request_type.name,
        })


class RequestPdfView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL

    def get(self, request, pk):
        request_obj = get_object_or_404(
            ServiceRequest.objects.select_related('request_type', 'requester', 'requester__org_unit', 'decided_by'),
            pk=pk,
        )
        if not can_view(request.user, request_obj):
            raise PermissionDenied('لا تملك صلاحية طباعة هذا الطلب.')

        tasks = Task.objects.for_entity('ServiceRequest', request_obj.pk).select_related('assignee')
        history = request_obj.history.select_related('actor')
        sections = [{'heading': 'التفاصيل', 'paragraphs': [request_obj.details]}]
        if tasks:
            sections.append({
                'heading': 'مهام دورة العمل',
                'table': {
                    'headers': ['المهمة', 'الدور', 'الحالة', 'الاستحقاق'],
                    'rows': [
                        [task.title, task.assignee_role or '—', task.status_label, pdf_datetime(task.due_at)]
                        for task in tasks
                    ],
                },
            })
        if history:
            sections.append({
                'heading': 'سجل الطلب',
                'table': {
                    'headers': ['التاريخ', 'الإجراء', 'المنفّذ', 'ملاحظات'],
                    'rows': [
                        [pdf_datetime(entry.at), entry.action,
                         entry.actor.display_name if entry.actor else 'النظام', entry.note or '—']
                        for entry in history
                    ],
                },
            })

        audit(actor=request.user, action='RequestPrinted', entity='ServiceRequest',
              entity_id=request_obj.pk, request=request)
        return pdf_response(
            filename=f'طلب-{request_obj.number}.pdf',
            title=f'طلب خدمة {request_obj.number}',
            subtitle=f'{request_obj.request_type.name} · {request_obj.status_label}',
            meta=[
                ('رقم الطلب', request_obj.number),
                ('نوع الطلب', request_obj.request_type.name),
                ('مقدّم الطلب', request_obj.requester.display_name),
                ('الوحدة التنظيمية', request_obj.requester.org_unit.name if request_obj.requester.org_unit else '—'),
                ('الحالة', request_obj.status_label),
                ('الأولوية', request_obj.priority_label),
                ('تاريخ الإنشاء', pdf_datetime(request_obj.created_at)),
                ('تاريخ التقديم', pdf_datetime(request_obj.submitted_at)),
                ('تاريخ البت', pdf_datetime(request_obj.decided_at)),
                ('البت بواسطة', request_obj.decided_by.display_name if request_obj.decided_by else '—'),
            ],
            sections=sections,
        )


class SubmitRequestView(CapabilityRequiredMixin, View):
    capability = Caps.REQUEST_SUBMIT

    def post(self, request, pk):
        request_obj = get_object_or_404(ServiceRequest, pk=pk, requester=request.user)
        try:
            submit_request(request_obj, request.user, request)
            messages.success(request, f'تم تقديم الطلب {request_obj.number} للاعتماد.')
        except ValidationError as error:
            messages.error(request, _error_text(error))
        return redirect('selfservice:detail', pk=request_obj.pk)


class DecideRequestView(CapabilityRequiredMixin, View):
    capability = Caps.REQUEST_MANAGE

    def post(self, request, pk):
        request_obj = get_object_or_404(ServiceRequest.objects.pending_for(request.user), pk=pk)
        decision = request.POST.get('decision', '')
        note = request.POST.get('note', '').strip()[:1000]
        try:
            decide_request(request_obj, request.user, decision, note, request)
            messages.success(request, 'تم تسجيل القرار على الطلب.')
        except ValidationError as error:
            messages.error(request, _error_text(error))
        return redirect('selfservice:detail', pk=request_obj.pk)


class WithdrawRequestView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL

    def post(self, request, pk):
        request_obj = get_object_or_404(ServiceRequest, pk=pk, requester=request.user)
        try:
            withdraw_request(request_obj, request.user, request)
            messages.success(request, 'تم سحب الطلب وإلغاء مهام الاعتماد المرتبطة به.')
        except ValidationError as error:
            messages.error(request, _error_text(error))
        return redirect('selfservice:detail', pk=request_obj.pk)


class CloseRequestView(CapabilityRequiredMixin, View):
    capability = Caps.PORTAL

    def post(self, request, pk):
        request_obj = get_object_or_404(ServiceRequest, pk=pk, requester=request.user)
        try:
            close_request(request_obj, request.user, request)
            messages.success(request, 'تم إغلاق الطلب.')
        except ValidationError as error:
            messages.error(request, _error_text(error))
        return redirect('selfservice:detail', pk=request_obj.pk)


class AnnouncementsView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.PORTAL
    template_name = 'selfservice/announcements.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='إعلانات التوظيف',
            page_subtitle='الفرص الوظيفية المعلنة وحالة التقديم',
            page_icon='megaphone',
            announcements=Announcement.objects.filter(is_active=True).order_by('-status', 'to_date'),
        )
        return context


class RequestTypeListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.REQUEST_MANAGE
    template_name = 'selfservice/request_types.html'
    context_object_name = 'types'
    table_export_name = 'أنواع-الطلبات'
    table_export_title = 'أنواع طلبات الخدمات الذاتية'
    table_audit_entity = 'RequestType'
    table_search_fields = ['code', 'name', 'approver_role']
    table_columns = [
        Column('code', 'الكود', align='end', sort_field='code'),
        Column('name', 'النوع', sort_field='name'),
        Column('approver_role', 'الدور المعتمد', sort_field='approver_role'),
        Column('sla_days', 'مدة الإنجاز', filter='none', align='end', sort_field='sla_days'),
        Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
               options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'غير نشط'}],
               export=lambda t: 'نشط' if t.is_active else 'غير نشط'),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        return RequestType.objects.order_by('name')

    def get_row_actions(self, obj):
        return [{'label': 'تعديل', 'icon': 'edit', 'modal': True,
                 'url': reverse('selfservice:type_edit', args=[obj.pk])}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='أنواع طلبات الخدمات',
            page_subtitle='تعريف أنواع الطلبات ودور الاعتماد ومدة الإنجاز',
            page_icon='file',
            create_url=reverse('selfservice:type_create'),
        )
        return context


class RequestTypeCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.REQUEST_MANAGE
    model = RequestType
    form_class = RequestTypeForm
    template_name = 'selfservice/type_form.html'
    fragment_template = 'selfservice/partials/type_form_fragment.html'

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Create', entity='RequestType',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, 'تمت إضافة نوع الطلب.')
        return response

    def get_success_url(self):
        return reverse('selfservice:types')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='نوع طلب جديد', page_subtitle='حدد بيانات النوع ودور الاعتماد',
                       page_icon='file')
        return context


class RequestTypeUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.REQUEST_MANAGE
    model = RequestType
    form_class = RequestTypeForm
    template_name = 'selfservice/type_form.html'
    fragment_template = 'selfservice/partials/type_form_fragment.html'

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Update', entity='RequestType',
              entity_id=self.object.pk, details=self.object.name, request=self.request)
        messages.success(self.request, 'تم تحديث نوع الطلب.')
        return response

    def get_success_url(self):
        return reverse('selfservice:types')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تعديل نوع طلب', page_subtitle=str(self.object), page_icon='file')
        return context
