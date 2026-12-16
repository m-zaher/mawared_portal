from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import calendar
import hashlib
import json
from collections import defaultdict
from io import BytesIO

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import CreateView, TemplateView, UpdateView

from accounts.permissions import Caps, CapabilityRequiredMixin
from core.services import audit, notify_role
from core.pdf import pdf_response
from core.table import Column, TableMixin

from ..forms import build_model_form
from .masters import ModalFormMixin
from ..models import (
    EventSession, GroupCoordinator, GroupTrainer, RewardSetting, RewardStatement, RewardStatementLine, Statuses,
)


def reward_setting_form_class():
    base = build_model_form(RewardSetting, [
        'category', 'calculation_method', 'hourly_rate', 'max_amount_monthly',
        'day_tiers', 'active', 'notes',
    ])

    class SettingForm(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.is_reward_setting = True
            self.fields['day_tiers'].widget = forms.HiddenInput()
            self.fields['calculation_method'].widget.attrs['data-reward-policy'] = ''
            for name in ('hourly_rate', 'max_amount_monthly'):
                self.fields[name].required = False
                self.fields[name].widget.attrs['min'] = '0'
            self.fields['max_amount_monthly'].help_text = 'حد أقصى موجب لإجمالي مكافأة الشخص خلال الشهر عبر جميع المجموعات.'
            if self.instance.pk:
                self.fields['category'].disabled = True
            else:
                used = set(RewardSetting.objects.values_list('category', flat=True))
                self.fields['category'].choices = [(key, label) for key, label in self.fields['category'].choices if key not in used]
            self.reward_tiers = self.instance.day_tiers or [{'from': '', 'to': '', 'rate': ''}]
            if self.is_bound:
                self.reward_tiers = [dict(zip(('from', 'to', 'rate'), row)) for row in zip(
                    self.data.getlist('tier_from'), self.data.getlist('tier_to'), self.data.getlist('tier_rate'))] or [
                        {'from': '', 'to': '', 'rate': ''}]

        def clean_day_tiers(self):
            if self.data.get('calculation_method') != 'DayTiers':
                return []
            lengths = [len(self.data.getlist(name)) for name in ('tier_from', 'tier_to', 'tier_rate')]
            if not lengths[0] or max(lengths) > 31 or len(set(lengths)) != 1:
                raise forms.ValidationError('أكمل بداية ونهاية وقيمة كل شريحة.')
            return self.reward_tiers

        def clean(self):
            data = super().clean()
            for name in ('hourly_rate', 'max_amount_monthly'):
                if data.get(name) is None:
                    data[name] = Decimal('0')
            if data.get('calculation_method') == 'DayTiers':
                data['hourly_rate'] = data['max_amount_monthly'] = Decimal('0')
            return data

    return SettingForm


def calculate_reward(policy, hours, days):
    """Calculate one person's monthly entitlement using Decimal arithmetic."""
    hours = Decimal(str(hours))
    if not hours.is_finite() or hours < 0 or days < 0:
        raise ValueError('مدة التنفيذ لا يمكن أن تكون سالبة أو غير صالحة.')
    detail = {'tiers': [], 'excluded_days': 0, 'amount_before_cap': '0'}
    counted_days = 0
    capped_hours = Decimal('0')
    if policy['method'] == 'DayTiers':
        amount = Decimal('0')
        counted_days = min(days, int(policy['tiers'][-1]['to']))
        for tier in policy['tiers']:
            if int(tier['from']) <= counted_days <= int(tier['to']):
                amount = counted_days * Decimal(str(tier['rate']))
                detail['tiers'].append({**tier, 'days': counted_days, 'amount': str(amount)})
                break
        detail['excluded_days'] = days - counted_days
    else:
        capped_hours = hours
        amount = capped_hours * Decimal(policy['rate'])
        detail['amount_before_cap'] = str(amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
        amount_cap = Decimal(policy['amount_cap'])
        if amount_cap:
            amount = min(amount, amount_cap)
    return amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), capped_hours, counted_days, detail


def reward_calculation(statement):
    first = date(statement.year, statement.month, 1)
    last = date(statement.year, statement.month, calendar.monthrange(statement.year, statement.month)[1])
    settings = list(RewardSetting.objects.filter(category=statement.category, active=True))
    if len(settings) != 1:
        raise ValueError('أكمل إعداد المكافأة الوحيد لهذه الفئة وفعّله قبل الاحتساب.')
    setting = settings[0]
    setting.full_clean()
    policy = {'setting_id': setting.pk, 'method': setting.calculation_method,
              'rate': str(setting.hourly_rate),
              'amount_cap': str(setting.max_amount_monthly), 'tiers': setting.day_tiers}
    sessions = list(EventSession.objects.filter(
        day__date__range=(first, last), counts_as_training=True, execution_status='Executed',
        day__group__status=Statuses.COMPLETED,
        day__group__event__status__in=[Statuses.COMPLETED, Statuses.CLOSED],
    ).select_related('day__group__event', 'trainer').order_by('day__date', 'pk'))
    group_ids = {session.day.group_id for session in sessions}
    assignments = defaultdict(list)
    if statement.category == 'Trainer':
        rows = GroupTrainer.objects.filter(group_id__in=group_ids, confirmation_status='Confirmed').select_related('trainer')
    else:
        rows = GroupCoordinator.objects.filter(group_id__in=group_ids).select_related('coordinator')
    for row in rows.order_by('pk'):
        assignments[row.group_id].append(row)
    people = {}
    for session in sessions:
        for row in assignments[session.day.group_id]:
            if statement.category == 'Trainer':
                if row.trainer_id != session.trainer_id or not row.trainer_id:
                    continue
                file_number = row.trainer.file_number
                name = row.trainer.full_name
            else:
                if row.from_date and session.day.date < row.from_date or row.to_date and session.day.date > row.to_date:
                    continue
                file_number = row.coordinator.file_number if row.coordinator_id else row.coordinator_file_number
                name = row.coordinator.full_name if row.coordinator_id else row.name
            file_number = (file_number or '').strip()
            if not file_number:
                raise ValueError(f'إسناد المجموعة {row.group_id} بلا رقم ملف؛ أكمل تعريف المستحق.')
            person = people.setdefault(file_number, {'name': name, 'sessions': [], 'sources': []})
            start, end = session.execution_interval()
            person['sessions'].append(session)
            person['sources'].append({'session': session.pk, 'group': session.day.group.code,
                'event': session.day.group.event.code, 'date': str(session.day.date),
                'start': str(start), 'end': str(end)})
    lines = []
    for file_number, person in sorted(people.items()):
        seconds = EventSession.execution_seconds(person['sessions'])
        hours = Decimal(seconds) / Decimal(3600)
        days = len({session.day.date for session in person['sessions']})
        amount, capped_hours, counted_days, detail = calculate_reward(policy, hours, days)
        detail['sources'] = person['sources']
        detail['seconds'] = seconds
        lines.append({'file_number': file_number, 'full_name': person['name'],
                      'hours': hours.quantize(Decimal('0.01')), 'capped_hours': capped_hours.quantize(Decimal('0.01')),
                      'hourly_rate': setting.hourly_rate if setting.calculation_method == 'Hourly' else Decimal('0'),
                      'days': days, 'counted_days': counted_days, 'amount': amount,
                      'calculation': detail, 'details': 'تنفيذ معتمد داخل الشهر؛ اليوم المتكرر للشخص يُحتسب مرة واحدة.'})
    fingerprint = hashlib.sha256(json.dumps({'policy': policy, 'lines': lines},
        sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    return policy, lines, fingerprint


def reward_statement_form_class():
    return build_model_form(RewardStatement, ['category', 'year', 'month', 'notes'])


# من يملك أيًا من هذه القدرات يرى بيانات الاستحقاق (مطابق لعنصر القائمة في التنقل).
REWARD_VIEW_CAPABILITIES = (
    Caps.TRAINING_REWARDS, Caps.TRAINING_OPERATIONS,
    Caps.TRAINING_SUPERVISE, Caps.TRAINING_APPROVE,
)


class RewardSettingListView(CapabilityRequiredMixin, TableMixin):
    any_capabilities = REWARD_VIEW_CAPABILITIES
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'إعدادات-الاستحقاق'
    table_export_title = 'إعدادات استحقاق المدربين والمنسقين'
    table_audit_entity = 'RewardSetting'
    table_search_fields = ['category', 'notes']
    table_columns = [
        Column('category', 'الفئة', filter='select', sort_field='category', export=lambda o: o.get_category_display()),
        Column('calculation_method', 'الحساب', filter='select', sort_field='calculation_method', export=lambda o: o.get_calculation_method_display()),
        Column('hourly_rate', 'أجر الساعة', filter='none', align='end', sort_field='hourly_rate'),
        Column('max_amount_monthly', 'سقف المبلغ الشهري', filter='none', align='end', sort_field='max_amount_monthly'),
        Column('active', 'نشط', filter='select', cast='bool', sort_field='active',
               options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'موقوف'}],
               export=lambda o: 'نشط' if o.active else 'موقوف'),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        return RewardSetting.objects.order_by('category')

    def get_row_actions(self, obj):
        if not self.request.user.has_cap(Caps.TRAINING_REWARDS):
            return []
        return [{'label': 'تعديل', 'icon': 'edit', 'modal': True,
                 'url': reverse('training:reward_setting_edit', args=[obj.pk])},
                {'label': 'حذف', 'icon': 'trash', 'tone': 'danger',
                 'url': reverse('training:reward_setting_delete', args=[obj.pk])}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='إعدادات الاستحقاقات',
                       page_subtitle='ساعات بسقف مبلغ شهري، أو سعر شريحة الأيام على كل الأيام المحتسبة',
                       page_icon='wallet', create_url=reverse('training:reward_setting_create'),
                       can_create=(self.request.user.has_cap(Caps.TRAINING_REWARDS)
                                   and RewardSetting.objects.count() < 2))
        return context


class RewardSettingCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_REWARDS
    model = RewardSetting
    template_name = 'training/model_form.html'

    def get(self, request, *args, **kwargs):
        if RewardSetting.objects.count() >= 2:
            messages.info(request, 'يوجد إعداد لكل فئة بالفعل؛ اختر الإعداد المطلوب لتعديله.')
            return redirect('training:reward_settings')
        return super().get(request, *args, **kwargs)

    def get_form_class(self):
        return reward_setting_form_class()

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        try:
            with transaction.atomic():
                response = super().form_valid(form)
        except IntegrityError:
            if not RewardSetting.objects.filter(category=form.cleaned_data['category']).exists():
                raise
            form.add_error('category', 'أُنشئ إعداد لهذه الفئة بالفعل؛ افتح الإعداد الموجود لتعديله.')
            return self.form_invalid(form)
        audit(actor=self.request.user, action='Create', module='training', entity='RewardSetting',
              entity_id=self.object.pk, details=str(self.object), request=self.request)
        messages.success(self.request, 'تم حفظ إعداد الاستحقاق.')
        return response

    def get_success_url(self):
        return reverse('training:reward_settings')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='إعداد استحقاق جديد', page_subtitle='إعداد واحد لكل فئة: آلية الحساب والأسعار والحد الأقصى',
                       page_icon='wallet', back_url=reverse('training:reward_settings'))
        return context


class RewardSettingUpdateView(ModalFormMixin, CapabilityRequiredMixin, UpdateView):
    capability = Caps.TRAINING_REWARDS
    model = RewardSetting
    template_name = 'training/model_form.html'
    context_object_name = 'object'

    def get_form_class(self):
        return reward_setting_form_class()

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Update', module='training', entity='RewardSetting',
              entity_id=self.object.pk, details=str(self.object), request=self.request)
        messages.success(self.request, 'تم تحديث إعداد الاستحقاق.')
        return response

    def get_success_url(self):
        return reverse('training:reward_settings')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='تعديل إعداد الاستحقاق', page_subtitle=str(self.object),
                       page_icon='wallet', back_url=reverse('training:reward_settings'))
        return context


class RewardSettingDeleteView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_REWARDS
    template_name = 'training/confirm_action.html'

    def get_context_data(self, **kwargs):
        setting = get_object_or_404(RewardSetting, pk=self.kwargs['pk'])
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='حذف إعداد استحقاق',
            page_subtitle=f'{setting.get_category_display()} · {setting.hourly_rate} ج.م/ساعة',
            page_icon='trash',
            message='سيتم حذف إعداد الاستحقاق نهائيًا. البيانات المولدة سابقًا لا تتأثر.',
            back_url=reverse('training:reward_settings'),
            button_label='حذف الإعداد', button_class='btn-danger',
        )
        return context

    def post(self, request, pk):
        setting = get_object_or_404(RewardSetting, pk=pk)
        audit(actor=request.user, action='Delete', module='training', entity='RewardSetting',
              entity_id=setting.pk, details=f'{setting.get_category_display()} · {setting.hourly_rate}',
              request=request, severity='warning')
        setting.delete()
        messages.success(request, 'تم حذف إعداد الاستحقاق.')
        return redirect('training:reward_settings')


class RewardStatementListView(CapabilityRequiredMixin, TableMixin):
    any_capabilities = REWARD_VIEW_CAPABILITIES
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'بيانات-الاستحقاق'
    table_export_title = 'بيانات استحقاق المدربين والمنسقين'
    table_audit_entity = 'RewardStatement'
    table_search_fields = ['code', 'category', 'notes']
    table_columns = [
        Column('code', 'الكود', sort_field='code', align='end'),
        Column('category', 'الفئة', filter='select', sort_field='category', export=lambda o: o.get_category_display()),
        Column('period', 'الفترة', filter='none', export=lambda o: f'{o.year}/{o.month:02d}'),
        Column('total_hours', 'الساعات', filter='none', align='end', sort_field='total_hours'),
        Column('total_amount', 'المبلغ', filter='none', align='end', sort_field='total_amount'),
        Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        return RewardStatement.objects.prefetch_related('lines').order_by('-year', '-month')

    def get_row_url(self, obj):
        return reverse('training:reward_statement_detail', args=[obj.pk])

    def get_row_actions(self, obj):
        actions = [{'label': 'فتح', 'icon': 'eye', 'url': reverse('training:reward_statement_detail', args=[obj.pk])}]
        if self.request.user.has_cap(Caps.TRAINING_REWARDS):
            actions.append({'label': 'حذف', 'icon': 'trash', 'tone': 'danger',
                            'url': reverse('training:reward_statement_delete', args=[obj.pk])})
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='بيانات الاستحقاقات',
                       page_subtitle='احتساب مستحقات المدربين والمنسقين شهريًا',
                       page_icon='wallet', create_url=reverse('training:reward_statement_create'),
                       can_create=self.request.user.has_cap(Caps.TRAINING_REWARDS))
        return context


class RewardStatementCreateView(ModalFormMixin, CapabilityRequiredMixin, CreateView):
    capability = Caps.TRAINING_REWARDS
    model = RewardStatement
    template_name = 'training/model_form.html'

    def get_form_class(self):
        return reward_statement_form_class()

    def form_valid(self, form):
        form.instance.created_by = self.request.user.username
        response = super().form_valid(form)
        audit(actor=self.request.user, action='Create', module='training', entity='RewardStatement',
              entity_id=self.object.pk, details=str(self.object), request=self.request)
        messages.success(self.request, 'تم إنشاء بيان الاستحقاق. اضغط توليد المستحقات.')
        return response

    def get_success_url(self):
        return reverse('training:reward_statement_detail', args=[self.object.pk])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='بيان استحقاق جديد', page_subtitle='الفئة والسنة والشهر',
                       page_icon='wallet', back_url=reverse('training:reward_statements'))
        return context


class RewardStatementDetailView(CapabilityRequiredMixin, TemplateView):
    any_capabilities = REWARD_VIEW_CAPABILITIES
    template_name = 'training/reward_statement_detail.html'

    def get_statement(self):
        return get_object_or_404(RewardStatement.objects.prefetch_related('lines'), pk=self.kwargs['pk'])

    def get(self, request, *args, **kwargs):
        format_name = request.GET.get('format')
        if format_name not in {'pdf', 'xlsx'}:
            return super().get(request, *args, **kwargs)
        statement = self.get_statement()
        headers = ['رقم الملف', 'الاسم', 'ساعات التنفيذ', 'الساعات المحتسبة', 'أيام التنفيذ',
                   'الأيام المحتسبة', 'أيام مستبعدة', 'أجر الساعة', 'المبلغ']
        rows = [[line.file_number, line.full_name, line.hours, line.capped_hours, line.days,
                 line.counted_days, line.calculation.get('excluded_days', 0), line.hourly_rate, line.amount]
                for line in statement.lines.all()]
        method = 'شرائح الأيام' if statement.policy_snapshot.get('method') == 'DayTiers' else 'بالساعات'
        if format_name == 'pdf':
            return pdf_response(filename=f'{statement.code}.pdf', title=f'بيان مكافآت {statement.get_category_display()}',
                subtitle=f'{statement.code} · {statement.year}/{statement.month:02d} · {statement.get_status_display()}',
                meta=[('آلية الحساب', method), ('الإجمالي', str(statement.total_amount)),
                      ('الاحتساب', str(statement.generated_at or 'بيان سابق'))], wide=True,
                sections=[{'heading': 'المستحقون', 'table': {'headers': headers,
                           'rows': [[str(value) for value in row] for row in rows],
                           'footer': f'الإجمالي: {statement.total_amount}'}},
                          {'heading': 'قاعدة الحساب المحفوظة',
                           'paragraphs': ([f"سعر الساعة: {statement.policy_snapshot.get('rate', '—')} · سقف المبلغ الشهري: {statement.policy_snapshot.get('amount_cap', '—')}"
                               ] if statement.policy_snapshot.get('method') != 'DayTiers' else [
                               f"من {tier['from']} إلى {tier['to']} يوم: {tier['rate']} لليوم على جميع الأيام المحتسبة."
                               for tier in statement.policy_snapshot.get('tiers', [])])}])
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'المكافآت'
        sheet.sheet_view.rightToLeft = True
        sheet.append([statement.code, f'{statement.year}/{statement.month:02d}', statement.get_status_display(), method])
        sheet.append(headers)
        for row in rows:
            sheet.append([("'" + value) if isinstance(value, str) and value.startswith(('=', '+', '-', '@')) else value for value in row])
        sheet.append(['الإجمالي', '', statement.total_hours, '', '', '', '', '', statement.total_amount])
        sheet.freeze_panes = 'C3'
        for name in ('A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I'):
            sheet.column_dimensions[name].width = 22 if name != 'B' else 32
        source_sheet = workbook.create_sheet('مصادر الحساب')
        source_sheet.sheet_view.rightToLeft = True
        source_sheet.append(['رقم الملف', 'الحدث', 'المجموعة', 'الجلسة', 'التاريخ', 'من', 'إلى'])
        for line in statement.lines.all():
            for source in line.calculation.get('sources', []):
                values = [line.file_number] + [source.get(key, '') for key in ('event', 'group', 'session', 'date', 'start', 'end')]
                source_sheet.append([("'" + value) if isinstance(value, str) and value.startswith(('=', '+', '-', '@')) else value for value in values])
        calculation_sheet = workbook.create_sheet('تفاصيل الحساب')
        calculation_sheet.sheet_view.rightToLeft = True
        calculation_sheet.append(['رقم الملف', 'من يوم', 'إلى يوم', 'الأيام المحتسبة', 'قيمة اليوم', 'مبلغ الشريحة',
                                  'المبلغ قبل السقف', 'سقف المبلغ الشهري'])
        for line in statement.lines.all():
            file_number = line.file_number
            if file_number.startswith(('=', '+', '-', '@')):
                file_number = "'" + file_number
            for tier in line.calculation.get('tiers', []):
                calculation_sheet.append([file_number, int(tier['from']), int(tier['to']), tier['days'],
                                          Decimal(str(tier['rate'])), Decimal(tier['amount'])])
            if not line.calculation.get('tiers'):
                calculation_sheet.append([file_number, '', '', '', '', '',
                    Decimal(line.calculation.get('amount_before_cap', str(line.amount))),
                    Decimal(statement.policy_snapshot.get('amount_cap', '0'))])
        output = BytesIO()
        workbook.save(output)
        response = HttpResponse(output.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="{statement.code}.xlsx"'
        return response

    def get_context_data(self, **kwargs):
        statement = self.get_statement()
        context = super().get_context_data(**kwargs)
        context.update(
            statement=statement, lines=statement.lines.all(),
            page_title=f'بيان استحقاق {statement.get_category_display()}',
            page_subtitle=f'{statement.year}/{statement.month:02d} · {statement.get_status_display()}',
            page_icon='wallet',
            can_manage=self.request.user.has_cap(Caps.TRAINING_REWARDS),
            can_approve=(self.request.user.has_cap(Caps.TRAINING_APPROVE)
                         and statement.status == Statuses.PENDING_APPROVAL),
        )
        return context

    @transaction.atomic
    def post(self, request, pk):
        statement = get_object_or_404(RewardStatement.objects.select_for_update(), pk=pk)
        action = request.POST.get('action', '')
        if action in {'generate', 'submit'}:
            if not request.user.has_cap(Caps.TRAINING_REWARDS):
                raise PermissionDenied('لا تملك صلاحية إدارة بيانات الاستحقاق.')
            if statement.status != Statuses.DRAFT:
                messages.error(request, 'لا يمكن تعديل أو إرسال بيان بعد إرساله للاعتماد.')
                return redirect('training:reward_statement_detail', pk=statement.pk)
            if action == 'generate':
                try:
                    self._generate(statement)
                except (ValueError, ValidationError) as error:
                    messages.error(request, 'تعذر الاحتساب: ' + str(error))
                    return redirect('training:reward_statement_detail', pk=statement.pk)
                messages.success(request, 'تم احتساب المكافآت من التنفيذ المعتمد وحفظ تفاصيل الحساب.')
            elif not statement.lines.exists():
                messages.error(request, 'ولّد المستحقات أولًا قبل إرسال البيان للاعتماد.')
                return redirect('training:reward_statement_detail', pk=statement.pk)
            else:
                if not self._is_current(statement, request):
                    return redirect('training:reward_statement_detail', pk=statement.pk)
                statement.status = Statuses.PENDING_APPROVAL
                statement.submitted_by = request.user.username
                statement.submitted_at = timezone.now()
                statement.return_reason = ''
                statement.save(update_fields=['status', 'submitted_by', 'submitted_at', 'return_reason'])
                notify_role('ApprovalOfficer', f'بيان استحقاق بانتظار الاعتماد: {statement}',
                            f'{statement.total_amount} ج.م',
                            reverse('training:reward_statement_detail', args=[statement.pk]),
                            category='Action', module='training', subject_type='RewardStatement',
                            subject_id=statement.pk)
                messages.success(request, 'تم إرسال البيان للاعتماد.')
        elif action == 'approve':
            if not request.user.has_cap(Caps.TRAINING_APPROVE):
                raise PermissionDenied('لا تملك صلاحية اعتماد بيانات الاستحقاق.')
            if statement.status != Statuses.PENDING_APPROVAL:
                messages.error(request, 'لا يمكن اعتماد البيان في حالته الحالية.')
                return redirect('training:reward_statement_detail', pk=statement.pk)
            if not self._is_current(statement, request):
                return redirect('training:reward_statement_detail', pk=statement.pk)
            statement.status = Statuses.APPROVED
            statement.approved_by = request.user.username
            statement.approved_at = timezone.now()
            statement.save(update_fields=['status', 'approved_by', 'approved_at'])
            messages.success(request, 'تم اعتماد بيان الاستحقاق.')
        elif action == 'return':
            if not request.user.has_cap(Caps.TRAINING_APPROVE):
                raise PermissionDenied('لا تملك صلاحية اعتماد بيانات الاستحقاق.')
            reason = request.POST.get('reason', '').strip()
            if statement.status != Statuses.PENDING_APPROVAL:
                messages.error(request, 'لا يمكن إرجاع البيان في حالته الحالية.')
                return redirect('training:reward_statement_detail', pk=statement.pk)
            if not reason:
                messages.error(request, 'سبب الإرجاع مطلوب.')
                return redirect('training:reward_statement_detail', pk=statement.pk)
            statement.status = Statuses.DRAFT
            statement.return_reason = reason
            statement.save(update_fields=['status', 'return_reason'])
            notify_role('TrainingPlanner', f'إرجاع بيان استحقاق للتعديل: {statement}',
                        reason, reverse('training:reward_statement_detail', args=[statement.pk]),
                        category='Action', module='training', subject_type='RewardStatement',
                        subject_id=statement.pk, required_action='تعديل البيان وإعادة إرساله')
            messages.success(request, 'تم إرجاع البيان للتعديل.')
        else:
            messages.error(request, 'إجراء غير معروف.')
            return redirect('training:reward_statement_detail', pk=statement.pk)
        audit(actor=request.user, action=f'RewardStatement{action.title()}', module='training',
              entity='RewardStatement', entity_id=statement.pk, details=str(statement), request=request)
        return redirect('training:reward_statement_detail', pk=statement.pk)

    def _generate(self, statement):
        policy, lines, signature = reward_calculation(statement)
        if not lines:
            assignment = ('إسناد المدرب المؤكد للجلسة' if statement.category == 'Trainer'
                          else 'إسناد المنسق الساري يوم التنفيذ')
            raise ValueError(f'لا توجد جلسات تدريب منفذة مستحقة خلال الشهر. راجع اكتمال المجموعة والحدث و{assignment}.')
        with transaction.atomic():
            statement.lines.all().delete()
            RewardStatementLine.objects.bulk_create([RewardStatementLine(statement=statement, **row) for row in lines])
            statement.total_hours = sum(row['hours'] for row in lines)
            statement.total_amount = sum(row['amount'] for row in lines)
            statement.policy_snapshot = policy
            statement.source_signature = signature
            statement.generated_at = timezone.now()
            statement.save(update_fields=['total_hours', 'total_amount', 'policy_snapshot', 'source_signature', 'generated_at'])

    def _is_current(self, statement, request):
        try:
            policy, lines, signature = reward_calculation(statement)
            if not statement.source_signature or statement.source_signature != signature:
                raise ValueError('تغيرت بيانات التنفيذ أو إعدادات الحساب؛ أعد توليد البيان قبل إرساله أو اعتماده.')
            stored = statement.lines.select_for_update().order_by('pk')
            if (not lines or statement.policy_snapshot != policy
                    or statement.total_amount != sum(row['amount'] for row in lines)
                    or statement.total_hours != sum(row['hours'] for row in lines)
                    or sorted(stored.values(*lines[0]), key=lambda row: row['file_number']) != lines):
                raise ValueError('سطور البيان أو إجمالياته لا تطابق الحساب. أعد توليد البيان قبل الاعتماد.')
        except (ValueError, ValidationError) as error:
            messages.error(request, str(error))
            return False
        return True


class RewardStatementDeleteView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_REWARDS
    template_name = 'training/confirm_action.html'

    def get_statement(self):
        return get_object_or_404(RewardStatement, pk=self.kwargs['pk'])

    def get_context_data(self, **kwargs):
        statement = self.get_statement()
        context = super().get_context_data(**kwargs)
        context.update(
            page_title='حذف بيان استحقاق',
            page_subtitle=f'{statement.get_category_display()} · {statement.year}/{statement.month:02d}',
            page_icon='trash',
            message='سيتم حذف البيان وسطوره نهائيًا. لا يمكن حذف بيان قيد الاعتماد أو معتمد.',
            back_url=reverse('training:reward_statement_detail', args=[statement.pk]),
            button_label='حذف البيان', button_class='btn-danger',
        )
        return context

    @transaction.atomic
    def post(self, request, pk):
        statement = get_object_or_404(RewardStatement.objects.select_for_update(), pk=pk)
        if statement.status != Statuses.DRAFT:
            messages.error(request, 'لا يمكن حذف بيان قيد الاعتماد أو معتمد.')
            return redirect('training:reward_statement_detail', pk=statement.pk)
        audit(actor=request.user, action='Delete', module='training', entity='RewardStatement',
              entity_id=statement.pk, details=str(statement), request=request, severity='warning')
        statement.delete()
        messages.success(request, 'تم حذف بيان الاستحقاق.')
        return redirect('training:reward_statements')
