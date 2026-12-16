from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import TemplateView

from accounts.models import Employee, User
from accounts.permissions import Caps, CapabilityRequiredMixin
from django.http import HttpResponse

from core.modals import is_modal_request, modal_done
from core.pdf import build_certificate_pdf, build_certificates_pdf, pdf_datetime
from core.services import audit, complete_notifications, notify, notify_role, safe_redirect_target
from core.table import Column, TableMixin

from ..access import event_in_scope, scoped_events
from ..models import (
    Certificate, EventGroup, GroupTargetAllocation, Nomination, NominationApology, NominationRequest, TrainingEvent,
    NominationRequestDelegate, Statuses, TrainingResult,
)
from .operations import purge_nomination_outcomes, results_sections


def _confirmed_count(request_row) -> int:
    return sum(
        1 for row in request_row.event.nominations.all()
        if row.org_unit_code == request_row.org_unit_code and row.status == 'Confirmed'
    )


def _delegated_count(request_row) -> int:
    return sum(row.quota for row in request_row.delegates.all() if row.status == 'Active')


def _remaining_count(request_row) -> int:
    return max(0, request_row.requested_count - _confirmed_count(request_row) - _delegated_count(request_row))


APOLOGY_REASONS = (
    ('Health', 'ظروف صحية'),
    ('Work', 'ظروف عمل'),
    ('Travel', 'سفر'),
    ('Personal', 'ظروف شخصية'),
    ('Other', 'أخرى'),
)
APOLOGY_REASON_LABELS = dict(APOLOGY_REASONS)
CLOSED_NOMINATION_STATUSES = {'Cancelled', 'Apology', 'Substituted'}
APOLOGY_BLOCKED_EVENT_STATUSES = {Statuses.COMPLETED, Statuses.CLOSED, Statuses.CANCELLED}
DELEGATE_ACTIVE = 'Active'
DELEGATE_COMPLETED = 'Completed'
DELEGATE_REVOKED = 'Revoked'
REQUEST_COMPLETED = 'Completed'
REQUEST_CLOSED = Statuses.CLOSED


def _can_manage_request(request_row, user) -> bool:
    return user.has_cap(Caps.TRAINING_NOMINATIONS) or request_row.manager_username == user.username


def _active_delegation(request_row, user):
    return request_row.delegates.filter(username=user.username, status=DELEGATE_ACTIVE).first()


def _delegate_used(delegate) -> int:
    return delegate.used_count


def _close_completed_delegates(request_row):
    for delegate in request_row.delegates.filter(status=DELEGATE_ACTIVE):
        if _delegate_used(delegate) >= delegate.quota:
            delegate.status = DELEGATE_COMPLETED
            delegate.save(update_fields=['status'])


def _sync_request_completion(request_row, actor, request=None):
    if request_row.status != Statuses.OPEN:
        return
    confirmed = Nomination.objects.filter(
        event=request_row.event, org_unit_code=request_row.org_unit_code, status='Confirmed',
    ).count()
    if confirmed < request_row.requested_count:
        return
    request_row.status = REQUEST_COMPLETED
    request_row.completed_at = timezone.now()
    request_row.completed_by = actor.username
    request_row.save(update_fields=['status', 'completed_at', 'completed_by'])
    complete_notifications('NominationRequest', request_row.pk)
    request_row.delegates.filter(status=DELEGATE_ACTIVE).update(status=DELEGATE_COMPLETED)
    notify_role('TrainingPlanner', f'اكتمل طلب ترشيح: {request_row.org_unit_name}',
                f'{request_row.event.code} · {confirmed} من {request_row.requested_count}',
                reverse('training:nomination_detail', args=[request_row.pk]), category='Info',
                module='training', subject_type='NominationRequest', subject_id=request_row.pk)
    audit(actor=actor, action='NominationRequestCompleted', module='training',
          entity='NominationRequest', entity_id=request_row.pk,
          details=f'{request_row.event.code} · {request_row.org_unit_name}', request=request)


class NominationListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'طلبات-الترشيح'
    table_export_title = 'طلبات الترشيح'
    table_audit_entity = 'NominationRequest'
    table_search_fields = ['event__code', 'event__name', 'org_unit_name', 'manager_name']
    table_columns = [
        Column('event', 'الحدث', filter_field='event__name', sort_field='event__name',
               sub=lambda o: o.event.program.name,
               export=lambda o: f'{o.event.code} — {o.event.name}'),
        Column('org_unit_name', 'الوحدة', sort_field='org_unit_name'),
        Column('requested_count', 'الحصة', filter='none', align='end', sort_field='requested_count'),
        Column('confirmed', 'مؤكد', filter='none', align='end', export=_confirmed_count),
        Column('delegated', 'مفوّض', filter='none', align='end', export=_delegated_count),
        Column('remaining', 'متبقي', filter='none', align='end', export=_remaining_count),
        Column('deadline', 'آخر موعد', filter='none', align='end', sort_field='deadline',
               export=lambda o: pdf_datetime(o.deadline)),
        Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def _scoped_queryset(self):
        queryset = NominationRequest.objects.select_related(
            'event', 'event__program').prefetch_related('delegates', 'event__nominations')
        user = self.request.user
        # المستخدم المقيد تنظيميًا (مدير وحدة مثلًا) يرى طلبات وحدته ومفوضيه فقط —
        # الصلاحية العامة (Global) وحدها ترى كل الطلبات.
        if not user.is_global:
            scope = Q(manager_username=user.username) | Q(delegates__username=user.username)
            if user.org_unit_id:
                scope |= Q(org_unit_code=user.org_unit.code)
            queryset = queryset.filter(scope).distinct()
        return queryset.order_by('-created_at')

    def _work_state(self):
        """الفلتر السريع النشط: المنسق يبدأ بمهامه المفتوحة، وصاحب صلاحية الإدارة يرى الكل."""
        if 'work' in self.request.GET:
            return self.request.GET.get('work', '').strip()
        if self.request.user.is_global or self.request.user.has_cap(Caps.TRAINING_NOMINATIONS):
            return ''
        return 'open'

    def apply_work_state(self, queryset, state):
        now = timezone.now()
        if state == 'open':
            return queryset.filter(status=Statuses.OPEN)
        if state == 'due':
            return queryset.filter(
                status=Statuses.OPEN, deadline__isnull=False,
                deadline__gte=now, deadline__lte=now + timedelta(days=3))
        if state == 'late':
            return queryset.filter(status=Statuses.OPEN, deadline__lt=now)
        if state == 'done':
            return queryset.filter(status__in=(REQUEST_COMPLETED, REQUEST_CLOSED))
        return queryset

    def get_base_queryset(self):
        return self.apply_work_state(self._scoped_queryset(), self._work_state())

    def get_row_url(self, obj):
        url = reverse('training:nomination_detail', args=[obj.pk])
        return f'{url}?{urlencode({"from": self.request.get_full_path()})}'

    def get_row_actions(self, obj):
        return [{'label': 'فتح', 'icon': 'eye', 'url': self.get_row_url(obj)}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        base = self._scoped_queryset()
        now = timezone.now()
        state = self._work_state()
        specs = [
            ('open', 'مفتوحة', base.filter(status=Statuses.OPEN)),
            ('due', 'قاربت المهلة', base.filter(
                status=Statuses.OPEN, deadline__isnull=False,
                deadline__gte=now, deadline__lte=now + timedelta(days=3))),
            ('late', 'متأخرة', base.filter(status=Statuses.OPEN, deadline__lt=now)),
            ('done', 'مكتملة', base.filter(status__in=(REQUEST_COMPLETED, REQUEST_CLOSED))),
            ('all', 'الكل', base),
        ]
        current = state or 'all'
        context.update(
            page_title='مهام الترشيح',
            page_subtitle='طلبات ترشيح الوحدات على الأحداث — المفتوحة والناهية بالمهلة',
            page_icon='usercheck',
            table_quick_filters=[
                {
                    'label': label,
                    'url': self.table_url(work=(None if key == 'all' else key)),
                    'count': queryset.count(),
                    'active': current == key,
                }
                for key, label, queryset in specs
            ],
        )
        return context


class NominationDetailView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/nomination_detail.html'

    def get_request_row(self):
        row = get_object_or_404(
            NominationRequest.objects.select_related('event', 'event__program').prefetch_related('delegates__jobs'),
            pk=self.kwargs['pk'],
        )
        user = self.request.user
        allowed = (_can_manage_request(row, user)
                   or _active_delegation(row, user) is not None
                   or (user.org_unit_id and row.org_unit_code == user.org_unit.code))
        if not allowed:
            raise PermissionDenied('طلب الترشيح خارج نطاق صلاحيتك التنظيمية.')
        return row

    def get_context_data(self, **kwargs):
        row = self.get_request_row()
        user = self.request.user
        can_manage = _can_manage_request(row, user)
        delegation = _active_delegation(row, user)
        back = self.request.GET.get('from', '')
        if not back or not url_has_allowed_host_and_scheme(
                back, allowed_hosts={self.request.get_host()}, require_https=self.request.is_secure()):
            back = reverse('training:nominations')
        context = super().get_context_data(**kwargs)
        context.update(
            row=row,
            back_url=back,
            back_label='العودة إلى مهام الترشيح',
            nominations=Nomination.objects.filter(
                event=row.event, org_unit_code=row.org_unit_code).select_related('group').order_by('-created_at'),
            page_title=f'ترشيحات {row.org_unit_name}',
            page_subtitle=f'{row.event.code} · {row.event.name} · الحصة {row.requested_count}',
            page_icon='usercheck',
            can_manage=can_manage,
            delegation=delegation,
            delegation_remaining=(max(0, delegation.quota - _delegate_used(delegation))
                                  if delegation else None),
            can_add=(row.status == Statuses.OPEN
                     and row.event.status in {Statuses.APPROVED, Statuses.OPEN_NOMINATION}
                     and (can_manage or delegation is not None)),
            can_withdraw=(row.status == Statuses.OPEN and can_manage),
            can_complete=(row.status == Statuses.OPEN and can_manage),
            can_remind=(row.status == Statuses.OPEN and can_manage),
            can_reopen=(row.status in {REQUEST_COMPLETED, REQUEST_CLOSED} and can_manage),
            can_reopen_now=(row.status in {REQUEST_COMPLETED, REQUEST_CLOSED} and can_manage
                            and row.event.status in {Statuses.OPEN_NOMINATION, Statuses.APPROVED}),
            apology_reason_labels=APOLOGY_REASON_LABELS,
            apologies=[{'row': item, 'reason_label': APOLOGY_REASON_LABELS.get(item.reason, item.reason)}
                       for item in row.event.apologies.filter(
                           nomination__org_unit_code=row.org_unit_code,
                       ).select_related('nomination').order_by('-created_at')],
            groups=row.event.groups.filter(unit_allocations__target_unit=row.target_unit,
                                           unit_allocations__allocated_count__gt=0).exclude(status=Statuses.CANCELLED).distinct()
            if row.event.groups.filter(unit_allocations__isnull=False).exists() else row.event.groups.exclude(status=Statuses.CANCELLED),
            employees=Employee.objects.filter(
                org_unit_code=row.org_unit_code, service_status='Active').order_by('full_name')[:1000]
            if row.org_unit_code else Employee.objects.none(),
        )
        return context

    @transaction.atomic
    def post(self, request, pk):
        row = get_object_or_404(NominationRequest, pk=pk)
        TrainingEvent.objects.select_for_update().get(pk=row.event_id)
        user = request.user
        can_manage = _can_manage_request(row, user)
        delegation = _active_delegation(row, user)
        if not (can_manage or delegation is not None):
            raise PermissionDenied
        action = request.POST.get('action', '')
        if action == 'add':
            if row.status != Statuses.OPEN:
                messages.error(request, 'طلب الترشيح غير مفتوح لاستقبال ترشيحات.')
                return redirect('training:nomination_detail', pk=row.pk)
            if delegation and not can_manage and _delegate_used(delegation) >= delegation.quota:
                messages.error(request, 'اكتملت الحصة المفوضة إليك.')
                return redirect('training:nomination_detail', pk=row.pk)
            file_number = request.POST.get('employee_file_number', '').strip()
            group = get_object_or_404(EventGroup, pk=request.POST.get('group'), event=row.event)
            if group.status == Statuses.CANCELLED or row.event.status not in {
                    Statuses.APPROVED, Statuses.OPEN_NOMINATION}:
                messages.error(request, 'جمع الترشيحات متاح فقط بعد اعتماد الحدث وفتحه للترشيحات.')
                return redirect('training:nomination_detail', pk=row.pk)
            quota_error = GroupTargetAllocation.quota_error(group, row.target_unit)
            if quota_error:
                messages.error(request, quota_error)
                return redirect('training:nomination_detail', pk=row.pk)
            employee = Employee.objects.filter(file_number=file_number, service_status='Active').first()
            if not employee:
                messages.error(request, 'رقم الملف غير موجود في بيانات SAP.')
                return redirect('training:nomination_detail', pk=row.pk)
            if employee.org_unit_code != row.org_unit_code and not request.user.is_superuser:
                messages.error(request, 'الموظف خارج نطاق وحدة طلب الترشيح.')
                return redirect('training:nomination_detail', pk=row.pk)
            existing = Nomination.objects.filter(
                event=row.event, employee_file_number=file_number).exclude(
                status__in=CLOSED_NOMINATION_STATUSES).first()
            if existing:
                messages.error(request, 'الموظف مرشح بالفعل في هذا الحدث.')
                return redirect('training:nomination_detail', pk=row.pk)
            confirmed = group.nominations.filter(status='Confirmed').count()
            waitlisted = confirmed >= group.capacity
            status = 'Waitlist' if waitlisted else 'Confirmed'
            Nomination.objects.create(
                event=row.event, group=group, target_unit=row.target_unit,
                employee_file_number=employee.file_number, employee_name=employee.full_name,
                job_title=employee.job_title, org_unit_code=employee.org_unit_code,
                org_unit_name=employee.org_unit_name, status=status,
                is_waitlist=waitlisted,
                confirmed_at=timezone.now() if status == 'Confirmed' else None,
                nominated_by=request.user.username,
                request_delegate=delegation if not can_manage else None,
            )
            if delegation and not can_manage:
                _close_completed_delegates(row)
            employee_user = User.objects.filter(employee_file_number=employee.file_number).first()
            if employee_user:
                notify(employee_user, f'ترشيح تدريبي: {row.event.name}',
                       f'{row.event.code} · {group.name} · {row.event.start_date:%d/%m/%Y}',
                       reverse('training:my_nominations'), category='Info', module='training',
                       subject_type='Nomination', subject_id=row.pk)
            audit(actor=request.user, action='NominationCreated', module='training', entity='Nomination',
                  entity_id=employee.file_number, details=f'{row.event.code}: {employee.full_name}',
                  request=request)
            _sync_request_completion(row, request.user, request)
            if waitlisted:
                messages.info(request, f'سعة المجموعة مكتملة؛ أُضيف {employee.full_name} إلى قائمة الانتظار.')
            else:
                messages.success(request, f'تم ترشيح {employee.full_name}.')
        elif action == 'confirm':
            if not can_manage:
                raise PermissionDenied
            nomination = get_object_or_404(Nomination, pk=request.POST.get('nomination'), event=row.event)
            if nomination.status == 'Confirmed':
                messages.info(request, 'الترشيح مؤكد بالفعل.')
                return redirect('training:nomination_detail', pk=row.pk)
            if nomination.status in CLOSED_NOMINATION_STATUSES:
                messages.error(request, 'لا يمكن تأكيد ترشيح في حالته الحالية.')
                return redirect('training:nomination_detail', pk=row.pk)
            confirmed = nomination.group.nominations.filter(status='Confirmed').count()
            if confirmed >= nomination.group.capacity:
                messages.error(request, 'سعة المجموعة مكتملة؛ انقل المرشح إلى قائمة الانتظار بدل التأكيد.')
                return redirect('training:nomination_detail', pk=row.pk)
            quota_error = GroupTargetAllocation.quota_error(nomination.group, nomination.target_unit)
            if quota_error:
                messages.error(request, quota_error)
                return redirect('training:nomination_detail', pk=row.pk)
            nomination.status = 'Confirmed'
            nomination.is_waitlist = False
            nomination.confirmed_at = timezone.now()
            nomination.save(update_fields=['status', 'is_waitlist', 'confirmed_at'])
            _sync_request_completion(row, request.user, request)
            messages.success(request, 'تم تأكيد الترشيح.')
        elif action == 'cancel':
            if not can_manage:
                raise PermissionDenied
            nomination = get_object_or_404(Nomination, pk=request.POST.get('nomination'), event=row.event)
            if nomination.status == 'Cancelled':
                messages.info(request, 'الترشيح ملغى بالفعل.')
            else:
                nomination.status = 'Cancelled'
                nomination.is_waitlist = False
                nomination.confirmed_at = None
                nomination.save(update_fields=['status', 'is_waitlist', 'confirmed_at'])
                purge_nomination_outcomes(nomination)
                _sync_request_completion(row, request.user, request)
                audit(actor=request.user, action='NominationCancelled', module='training',
                      entity='Nomination', entity_id=nomination.pk,
                      details=f'{row.event.code}: {nomination.employee_name}', request=request,
                      severity='warning')
                messages.success(request, 'تم إلغاء الترشيح.')
        elif action == 'waitlist':
            if not can_manage:
                raise PermissionDenied
            nomination = get_object_or_404(Nomination, pk=request.POST.get('nomination'), event=row.event)
            if nomination.status in CLOSED_NOMINATION_STATUSES:
                messages.error(request, 'لا يمكن نقل ترشيح ملغى أو معتذر إلى قائمة الانتظار.')
            else:
                nomination.status = 'Waitlist'
                nomination.is_waitlist = True
                nomination.confirmed_at = None
                nomination.save(update_fields=['status', 'is_waitlist', 'confirmed_at'])
                audit(actor=request.user, action='NominationWaitlisted', module='training',
                      entity='Nomination', entity_id=nomination.pk,
                      details=f'{row.event.code}: {nomination.employee_name}', request=request)
                messages.success(request, 'تم نقل المرشح إلى قائمة الانتظار.')
        elif action == 'promote':
            if not can_manage:
                raise PermissionDenied
            nomination = get_object_or_404(Nomination, pk=request.POST.get('nomination'), event=row.event)
            quota_error = GroupTargetAllocation.quota_error(nomination.group, nomination.target_unit, nomination.pk)
            if quota_error:
                messages.error(request, quota_error)
                return redirect('training:nomination_detail', pk=row.pk)
            if nomination.status != 'Waitlist':
                messages.error(request, 'الترشيح ليس في قائمة الانتظار.')
            elif nomination.group.nominations.filter(status='Confirmed').count() >= nomination.group.capacity:
                messages.error(request, 'سعة المجموعة مكتملة؛ لا يمكن تثبيت المرشح الآن.')
            else:
                nomination.status = 'Confirmed'
                nomination.is_waitlist = False
                nomination.confirmed_at = timezone.now()
                nomination.save(update_fields=['status', 'is_waitlist', 'confirmed_at'])
                employee_user = User.objects.filter(
                    employee_file_number=nomination.employee_file_number).first()
                if employee_user:
                    notify(employee_user, f'تأكيد ترشيح تدريبي: {row.event.name}',
                           f'{row.event.code} · {nomination.group.name} · {row.event.start_date:%d/%m/%Y}',
                           reverse('training:my_nominations'), category='Info', module='training',
                           subject_type='Nomination', subject_id=nomination.pk,
                           template_code='NOMINATION_CONFIRMED',
                           context={'event_name': row.event.name,
                                    'group_name': nomination.group.name if nomination.group else 'لم تحدد',
                                    'start_date': row.event.start_date})
                audit(actor=request.user, action='NominationPromoted', module='training',
                      entity='Nomination', entity_id=nomination.pk,
                      details=f'{row.event.code}: {nomination.employee_name}', request=request)
                _sync_request_completion(row, request.user, request)
                messages.success(request, 'تم تثبيت المرشح من قائمة الانتظار.')
        elif action == 'withdraw':
            if not can_manage:
                raise PermissionDenied
            reason = request.POST.get('reason', '').strip()
            if row.status != Statuses.OPEN:
                messages.error(request, 'طلب الترشيح ليس مفتوحًا لسحبه.')
            elif not reason:
                messages.error(request, 'سبب سحب الطلب مطلوب.')
            else:
                with transaction.atomic():
                    row.status = Statuses.CANCELLED
                    row.close_reason = reason[:500]
                    row.closed_at = timezone.now()
                    row.closed_by = request.user.username
                    row.save(update_fields=['status', 'close_reason', 'closed_at', 'closed_by'])
                    complete_notifications('NominationRequest', row.pk)
                    Nomination.objects.filter(
                        event=row.event, org_unit_code=row.org_unit_code, status='Pending',
                    ).update(status='Cancelled')
                notify_role('TrainingPlanner', f'سحب طلب ترشيح: {row.org_unit_name}',
                            f'{row.event.code} · {reason}',
                            reverse('training:nominations'), category='Warning', module='training',
                            subject_type='NominationRequest', subject_id=row.pk)
                audit(actor=request.user, action='NominationRequestWithdrawn', module='training',
                      entity='NominationRequest', entity_id=row.pk,
                      details=f'{row.event.code} · {row.org_unit_name}: {reason}', request=request,
                      severity='warning')
                messages.success(request, 'تم سحب طلب الترشيح وإلغاء الترشيحات المبدئية.')
        elif action == 'delegate':
            if not can_manage:
                raise PermissionDenied
            if row.status != Statuses.OPEN:
                messages.error(request, 'لا يمكن التفويض في طلب غير مفتوح.')
                return redirect('training:nomination_detail', pk=row.pk)
            username = request.POST.get('username', '').strip()
            try:
                quota = int(request.POST.get('quota') or 0)
            except (TypeError, ValueError):
                quota = 0
            if not username:
                messages.error(request, 'اسم المستخدم المفوّض إليه مطلوب.')
            elif row.delegates.filter(username=username).exists():
                messages.error(request, 'يوجد تفويض مسجل لهذا المستخدم على الطلب.')
            elif quota < 1 or quota > row.remaining_count:
                messages.error(request, 'الحصة المفوضة تتجاوز المتاح.')
            else:
                NominationRequestDelegate.objects.create(
                    request=row, username=username,
                    full_name=request.POST.get('full_name', '').strip(),
                    employee_file_number=request.POST.get('employee_file_number', '').strip(),
                    quota=quota, delegated_by=request.user.username,
                )
                delegate_user = User.objects.filter(username=username).first()
                if delegate_user:
                    notify(delegate_user, f'تفويض ترشيح: {row.event.name}',
                           f'{row.event.code} · {row.org_unit_name} · الحصة {quota}',
                           reverse('training:nomination_detail', args=[row.pk]), category='Action',
                           module='training', subject_type='NominationRequest', subject_id=row.pk,
                           required_action='استكمال الترشيحات ضمن الحصة المفوضة')
                audit(actor=request.user, action='NominationDelegateCreated', module='training',
                      entity='NominationRequestDelegate', entity_id=row.pk,
                      details=f'{row.event.code} · {row.org_unit_name} · {username}: {quota}',
                      request=request)
                messages.success(request, 'تم حفظ التفويض.')
        elif action == 'revoke-delegate':
            if not can_manage:
                raise PermissionDenied
            delegate = get_object_or_404(
                NominationRequestDelegate, pk=request.POST.get('delegate'), request=row)
            if delegate.status != DELEGATE_ACTIVE:
                messages.error(request, 'التفويض غير نشط بالفعل.')
            else:
                delegate.status = DELEGATE_REVOKED
                delegate.save(update_fields=['status'])
                delegate_user = User.objects.filter(username=delegate.username).first()
                if delegate_user:
                    complete_notifications('NominationRequest', row.pk, users=[delegate_user])
                    notify(delegate_user, f'سحب تفويض ترشيح: {row.event.name}',
                           f'{row.event.code} · {row.org_unit_name}',
                           reverse('training:nomination_detail', args=[row.pk]), category='Warning',
                           module='training', subject_type='NominationRequest', subject_id=row.pk)
                audit(actor=request.user, action='NominationDelegateRevoked', module='training',
                      entity='NominationRequestDelegate', entity_id=delegate.pk,
                      details=f'{row.event.code} · {row.org_unit_name} · {delegate.full_name or delegate.username}',
                      request=request, severity='warning')
                messages.success(request, 'تم سحب التفويض.')
        elif action == 'update-delegate':
            if not can_manage:
                raise PermissionDenied
            delegate = get_object_or_404(
                NominationRequestDelegate, pk=request.POST.get('delegate'), request=row)
            try:
                quota = int(request.POST.get('quota') or 0)
            except (TypeError, ValueError):
                quota = 0
            used = delegate.used_count
            others = row.delegated_count - delegate.quota
            if delegate.status == DELEGATE_REVOKED:
                messages.error(request, 'لا يمكن تعديل تفويض مسحوب.')
            elif quota < max(1, used):
                messages.error(request, f'لا يمكن خفض الحصة إلى أقل من المستخدم ({used}).')
            elif row.confirmed_count + others + quota > row.requested_count:
                messages.error(request, 'مجموع حصص المفوّضين سيتجاوز العدد المطلوب للطلب.')
            else:
                old_quota = delegate.quota
                delegate.quota = quota
                if delegate.status == DELEGATE_COMPLETED and quota > used:
                    delegate.status = DELEGATE_ACTIVE
                delegate.save(update_fields=['quota', 'status'])
                audit(actor=request.user, action='NominationDelegateUpdated', module='training',
                      entity='NominationRequestDelegate', entity_id=delegate.pk,
                      details=f'{row.event.code} · {delegate.username}: {old_quota} → {quota}',
                      request=request)
                messages.success(request, 'تم تحديث حصة التفويض.')
        elif action == 'remind':
            if not can_manage:
                raise PermissionDenied
            if row.status != Statuses.OPEN:
                messages.error(request, 'لا يمكن إرسال تذكير لطلب غير مفتوح.')
            else:
                sent = 0
                deadline = row.deadline.strftime('%d/%m/%Y') if row.deadline else 'قريبًا'
                route = reverse('training:nomination_detail', args=[row.pk])
                if row.remaining_count > 0 and row.manager_username:
                    manager = User.objects.filter(username=row.manager_username, is_active=True).first()
                    if manager:
                        notify(manager, f'تذكير بترشيحات: {row.event.name}',
                               f'{row.event.code} · {row.org_unit_name} · المتبقي {row.remaining_count}',
                               route, category='Action', module='training',
                               required_action=f'رشّح أو فوّض المتبقي {row.remaining_count} قبل {deadline}',
                               recipient_reason='طلب ترشيح وحدتك لم يكتمل بعد.',
                               subject_type='NominationRequest', subject_id=row.pk)
                        sent += 1
                for delegate in row.delegates.filter(status=DELEGATE_ACTIVE):
                    remaining = max(0, delegate.quota - delegate.used_count)
                    delegate_user = User.objects.filter(username=delegate.username, is_active=True).first()
                    if remaining <= 0 or not delegate_user:
                        continue
                    notify(delegate_user, f'تذكير بحصة تفويض: {row.event.name}',
                           f'{row.event.code} · {row.org_unit_name} · المتبقي {remaining}',
                           route, category='Action', module='training',
                           required_action=f'رشّح المتبقي {remaining} من حصتك قبل {deadline}',
                           recipient_reason='طلب ترشيح مفوّض إليك لم يكتمل بعد.',
                           subject_type='NominationRequest', subject_id=row.pk)
                    sent += 1
                if sent:
                    audit(actor=request.user, action='NominationReminderSent', module='training',
                          entity='NominationRequest', entity_id=row.pk,
                          details=f'{row.event.code} · {row.org_unit_name} · {sent} مستلم', request=request)
                    messages.success(request, f'تم إرسال التذكير إلى {sent} مستخدم.')
                else:
                    messages.info(request, 'لا يوجد مستلمون لديهم حصص متبقية.')
        elif action == 'remind-delegate':
            if not can_manage:
                raise PermissionDenied
            delegate = get_object_or_404(
                NominationRequestDelegate, pk=request.POST.get('delegate'), request=row)
            remaining = max(0, delegate.quota - delegate.used_count)
            delegate_user = User.objects.filter(username=delegate.username, is_active=True).first()
            if row.status != Statuses.OPEN:
                messages.error(request, 'الطلب غير مفتوح.')
            elif remaining <= 0:
                messages.error(request, 'لا يوجد متبقٍ لدى هذا المفوّض.')
            elif not delegate_user:
                messages.error(request, 'لا يوجد حساب مستخدم نشط لهذا المفوّض.')
            else:
                deadline = row.deadline.strftime('%d/%m/%Y') if row.deadline else 'قريبًا'
                notify(delegate_user, f'تذكير بحصة تفويض: {row.event.name}',
                       f'{row.event.code} · {row.org_unit_name} · المتبقي {remaining}',
                       reverse('training:nomination_detail', args=[row.pk]), category='Action',
                       module='training',
                       required_action=f'رشّح المتبقي {remaining} من حصتك قبل {deadline}',
                       recipient_reason='طلب ترشيح مفوّض إليك لم يكتمل بعد.',
                       subject_type='NominationRequest', subject_id=row.pk)
                audit(actor=request.user, action='NominationReminderSent', module='training',
                      entity='NominationRequestDelegate', entity_id=delegate.pk,
                      details=f'{row.event.code} · {delegate.username}', request=request)
                messages.success(request, 'تم إرسال التذكير للمفوّض.')
        elif action == 'assign-manager':
            if not can_manage:
                raise PermissionDenied
            if row.status not in {Statuses.OPEN, REQUEST_COMPLETED}:
                messages.error(request, 'لا يمكن تغيير مدير الوحدة في حالة الطلب الحالية.')
                return redirect('training:nomination_detail', pk=row.pk)
            file_number = request.POST.get('manager_file_number', '').strip()[:30]
            manager_name = request.POST.get('manager_name', '').strip()[:160]
            target = (User.objects.filter(employee_file_number=file_number, is_active=True).first()
                      if file_number else None)
            if file_number and target is None:
                messages.error(request, 'لا يوجد حساب مستخدم نشط بهذا الرقم الوظيفي.')
                return redirect('training:nomination_detail', pk=row.pk)
            old = row.manager_username
            row.manager_username = target.username if target else ''
            row.manager_name = target.full_name if target else (manager_name if file_number else '')
            row.manager_file_number = file_number if target else ''
            row.save(update_fields=['manager_username', 'manager_name', 'manager_file_number'])
            audit(actor=request.user, action='NominationManagerAssigned', module='training',
                  entity='NominationRequest', entity_id=row.pk,
                  details=f'{row.event.code} · {row.org_unit_name} · {old or "—"} → '
                          f'{row.manager_username or "—"}', request=request)
            if target and target.username != old:
                notify(target, f'تعيين مسؤول ترشيحات: {row.org_unit_name}',
                       f'أُسندت إليك إدارة ترشيحات وحدة {row.org_unit_name} لفعالية '
                       f'{row.event.code} · {row.event.name}.',
                       reverse('training:nomination_detail', args=[row.pk]),
                       category='Action', module='training',
                       subject_type='NominationRequest', subject_id=row.pk,
                       required_action='ترشيح العاملين وفق حصة المجموعة',
                       aggregate_key=f'nomination-manager:{row.pk}',
                       actor_username=request.user.username)
            messages.success(request,
                             f'تم تحديث مدير وحدة {row.org_unit_name}'
                             + (f' إلى {target.display_name or target.username}.' if target else ' (أُزيل).'))
        elif action == 'complete':
            if not can_manage:
                raise PermissionDenied
            if row.status != Statuses.OPEN:
                messages.error(request, 'الطلب غير مفتوح.')
            else:
                row.status = REQUEST_COMPLETED
                row.completed_at = timezone.now()
                row.completed_by = request.user.username
                row.save(update_fields=['status', 'completed_at', 'completed_by'])
                complete_notifications('NominationRequest', row.pk)
                row.delegates.filter(status=DELEGATE_ACTIVE).update(status=DELEGATE_COMPLETED)
                audit(actor=request.user, action='NominationRequestCompleted', module='training',
                      entity='NominationRequest', entity_id=row.pk,
                      details=f'{row.event.code} · {row.org_unit_name} · إنهاء يدوي', request=request)
                messages.success(request, 'تم إنهاء طلب الترشيح.')
        elif action == 'reopen':
            if not can_manage:
                raise PermissionDenied
            if row.status not in {REQUEST_COMPLETED, REQUEST_CLOSED}:
                messages.error(request, 'الطلب مفتوح بالفعل.')
            elif row.event.status not in {Statuses.OPEN_NOMINATION, Statuses.APPROVED}:
                messages.error(request, 'لا يمكن إعادة الفتح بعد إغلاق الحدث أو بدء تنفيذه.')
            else:
                row.status = Statuses.OPEN
                row.completed_at = None
                row.completed_by = ''
                row.closed_at = None
                row.closed_by = ''
                row.close_reason = ''
                row.save(update_fields=['status', 'completed_at', 'completed_by',
                                        'closed_at', 'closed_by', 'close_reason'])
                for delegate in row.delegates.filter(status=DELEGATE_COMPLETED):
                    if _delegate_used(delegate) < delegate.quota:
                        delegate.status = DELEGATE_ACTIVE
                        delegate.save(update_fields=['status'])
                notify_role('TrainingPlanner', f'إعادة فتح طلب ترشيح: {row.org_unit_name}',
                            f'{row.event.code} · المتبقي {row.remaining_count}',
                            reverse('training:nomination_detail', args=[row.pk]), category='Action',
                            module='training', subject_type='NominationRequest', subject_id=row.pk)
                audit(actor=request.user, action='NominationRequestReopened', module='training',
                      entity='NominationRequest', entity_id=row.pk,
                      details=f'{row.event.code} · {row.org_unit_name}', request=request)
                messages.success(request, 'تم إعادة فتح طلب الترشيح.')
        return redirect('training:nomination_detail', pk=row.pk)


class MyNominationsView(CapabilityRequiredMixin, TableMixin):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'ترشيحاتي'
    table_export_title = 'ترشيحاتي التدريبية'
    table_audit_entity = 'Nomination'
    table_search_fields = ['event__code', 'event__name', 'event__program__name']
    table_columns = [
        Column('event', 'الحدث', filter_field='event__name', sort_field='event__name',
               sub=lambda o: o.event.program.name,
               export=lambda o: f'{o.event.code} — {o.event.name}'),
        Column('group', 'المجموعة', filter='none', sort_field='group__name', export=lambda o: o.group.name),
        Column('period', 'الفترة', filter='none', export=lambda o: f'{o.event.start_date} — {o.event.end_date}'),
        Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: o.get_status_display()),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        code = self.request.user.employee_file_number
        return Nomination.objects.select_related('event', 'event__program', 'group').filter(
            employee_file_number=code).order_by('-created_at')

    def get_row_url(self, obj):
        return reverse('training:event_detail', args=[obj.event_id])

    def get_row_actions(self, obj):
        actions = [{'label': 'فتح الحدث', 'icon': 'eye', 'url': reverse('training:event_detail', args=[obj.event_id])}]
        if (obj.status not in CLOSED_NOMINATION_STATUSES
                and obj.event.status not in {Statuses.COMPLETED, Statuses.CANCELLED}):
            actions.append({'label': 'اعتذار/سحب', 'icon': 'ban', 'tone': 'danger',
                            'url': reverse('training:nomination_apology', args=[obj.pk])})
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='ترشيحاتي التدريبية', page_subtitle='البرامج التي رُشحت لها وحالتها',
                       page_icon='cap')
        return context


class NominationApologyView(CapabilityRequiredMixin, TemplateView):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/nomination_apology.html'

    def get_nomination(self):
        nomination = get_object_or_404(
            Nomination.objects.select_related('event', 'event__program', 'group'),
            pk=self.kwargs['pk'],
        )
        user = self.request.user
        request_row = NominationRequest.objects.filter(
            event=nomination.event, org_unit_code=nomination.org_unit_code).first()
        allowed = (
            user.is_global
            or nomination.employee_file_number == user.employee_file_number
            or user.has_cap(Caps.TRAINING_NOMINATIONS)
            or (user.org_unit_id and nomination.org_unit_code == user.org_unit.code)
            or (request_row is not None and request_row.manager_username == user.username)
        )
        if not allowed:
            raise PermissionDenied('هذا الترشيح خارج نطاق صلاحيتك التنظيمية.')
        return nomination, request_row

    def get_context_data(self, **kwargs):
        nomination, request_row = self.get_nomination()
        user = self.request.user
        context = super().get_context_data(**kwargs)
        context.update(
            nomination=nomination, request_row=request_row,
            reasons=APOLOGY_REASONS,
            can_substitute=user.has_cap(Caps.TRAINING_NOMINATIONS) or user.is_global,
            can_request=(nomination.status not in CLOSED_NOMINATION_STATUSES
                         and nomination.event.status not in APOLOGY_BLOCKED_EVENT_STATUSES),
            has_pending=nomination.apologies.filter(status=Statuses.PENDING_APPROVAL).exists(),
            apologies=[{'row': row, 'reason_label': APOLOGY_REASON_LABELS.get(row.reason, row.reason)}
                       for row in nomination.apologies.all().order_by('-created_at')],
            page_title='اعتذار عن ترشيح',
            page_subtitle=f'{nomination.event.code} · {nomination.event.name} · {nomination.group.name}',
            page_icon='usercheck',
            back_url=(reverse('training:nomination_detail', args=[request_row.pk]) if request_row
                      else reverse('training:my_nominations')),
        )
        return context

    def post(self, request, pk):
        nomination, request_row = self.get_nomination()
        user = request.user
        back = reverse('training:nomination_apology', args=[nomination.pk])
        if nomination.status in CLOSED_NOMINATION_STATUSES:
            messages.error(request, 'لا يمكن تسجيل اعتذار لهذا الترشيح في حالته الحالية.')
            return redirect(back)
        if nomination.event.status in APOLOGY_BLOCKED_EVENT_STATUSES:
            messages.error(request, 'لا يمكن الاعتذار بعد انتهاء الحدث أو إغلاقه أو إلغائه.')
            return redirect(back)
        if nomination.apologies.filter(status=Statuses.PENDING_APPROVAL).exists():
            messages.error(request, 'يوجد طلب اعتذار قيد المراجعة لهذا الترشيح.')
            return redirect(back)
        apology_type = request.POST.get('type', 'Apology')
        if apology_type not in {'Apology', 'Substitution'}:
            apology_type = 'Apology'
        if apology_type == 'Substitution' and not (user.has_cap(Caps.TRAINING_NOMINATIONS) or user.is_global):
            raise PermissionDenied('طلب الاستبدال متاح لإدارة الترشيحات فقط.')
        reason = request.POST.get('reason', 'Other')
        if reason not in APOLOGY_REASON_LABELS:
            reason = 'Other'
        notes = request.POST.get('notes', '').strip()[:500]
        substitute_file = ''
        substitute_name = ''
        if apology_type == 'Substitution':
            substitute_file = request.POST.get('substitute_file_number', '').strip()
            if not substitute_file:
                messages.error(request, 'رقم ملف البديل مطلوب لطلب الاستبدال.')
                return redirect(back)
            if substitute_file == nomination.employee_file_number:
                messages.error(request, 'لا يمكن أن يكون البديل نفس الموظف.')
                return redirect(back)
            substitute = Employee.objects.filter(file_number=substitute_file).first()
            if not substitute:
                messages.error(request, 'الموظف البديل غير موجود في بيانات SAP.')
                return redirect(back)
            if substitute.service_status != 'Active':
                messages.error(request, 'الموظف البديل غير نشط في بيانات SAP.')
                return redirect(back)
            if Nomination.objects.filter(
                    event=nomination.event, employee_file_number=substitute_file,
            ).exclude(status='Cancelled').exists():
                messages.error(request, 'الموظف البديل مرشح بالفعل في نفس الحدث.')
                return redirect(back)
            substitute_name = substitute.full_name
        apology = NominationApology.objects.create(
            event=nomination.event, nomination=nomination, type=apology_type, reason=reason,
            notes=notes, substitute_file_number=substitute_file, substitute_name=substitute_name,
        )
        notify_role('TrainingPlanner', f'طلب اعتذار بانتظار المراجعة: {nomination.employee_name}',
                    f'{nomination.event.code} · {nomination.group.name} · {APOLOGY_REASON_LABELS[reason]}',
                    reverse('training:event_detail', args=[nomination.event_id]), category='Action',
                    module='training', subject_type='NominationApology', subject_id=apology.pk,
                    required_action='مراجعة طلب الاعتذار')
        audit(actor=user, action='NominationApologyRequested', module='training',
              entity='NominationApology', entity_id=apology.pk,
              details=(f'{nomination.event.code}: {nomination.employee_name} · '
                       f'{APOLOGY_REASON_LABELS[reason]} · {apology_type}'),
              request=request)
        messages.success(request, 'تم إرسال الطلب للمراجعة.')
        if nomination.employee_file_number == user.employee_file_number:
            return redirect('training:my_nominations')
        if request_row:
            return redirect('training:nomination_detail', pk=request_row.pk)
        return redirect('training:event_detail', pk=nomination.event_id)


class MyResultsView(CapabilityRequiredMixin, TableMixin):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'نتائجي-التدريبية'
    table_export_title = 'نتائجي التدريبية'
    table_audit_entity = 'TrainingResult'
    table_search_fields = ['event__code', 'event__name', 'event__program__name']
    table_columns = [
        Column('event', 'الحدث', filter_field='event__name', sort_field='event__name',
               sub=lambda o: o.event.program.name,
               export=lambda o: f'{o.event.code} — {o.event.name}'),
        Column('attendance_percent', 'الحضور', filter='none', align='end',
               export=lambda o: f'{o.attendance_percent}%'),
        Column('final_score', 'الدرجة', filter='none', align='end'),
        Column('status', 'النتيجة', filter='select', sort_field='status', export=lambda o: o.status_label),
        Column('approved', 'معتمد', filter='select', cast='bool', sort_field='approved',
               options=[{'value': '1', 'label': 'معتمد'}, {'value': '0', 'label': 'غير معتمد'}],
               export=lambda o: 'معتمد' if o.approved else 'غير معتمد'),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        return TrainingResult.objects.select_related(
            'event', 'event__program', 'certificate').filter(
            employee_file_number=self.request.user.employee_file_number).order_by('-created_at')

    def get_row_actions(self, obj):
        certificate = getattr(obj, 'certificate', None)
        if certificate and (not certificate.revoked
                            or self.request.user.is_global
                            or self.request.user.has_cap(Caps.TRAINING_APPROVE)):
            return [{'label': 'طباعة الشهادة', 'icon': 'print', 'target': '_blank',
                     'url': reverse('training:certificate_pdf', args=[certificate.pk])}]
        return []

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='نتائجي التدريبية', page_subtitle='النتائج المعتمدة وشهاداتك',
                       page_icon='award')
        return context


class CertificateListView(CapabilityRequiredMixin, TableMixin):
    capability = Caps.TRAINING_VIEW
    template_name = 'training/list_base.html'
    context_object_name = 'objects'
    table_export_name = 'الشهادات'
    table_export_title = 'الشهادات التدريبية'
    table_audit_entity = 'Certificate'
    table_search_fields = ['code', 'employee_file_number', 'employee_name', 'program_name', 'event_code']
    table_columns = [
        Column('code', 'رقم الشهادة', sort_field='code'),
        Column('employee_name', 'الموظف', sort_field='employee_name', sub=lambda o: o.employee_file_number),
        Column('program_name', 'البرنامج', sort_field='program_name'),
        Column('event_code', 'الحدث', sort_field='event_code'),
        Column('type', 'النوع', filter='select', sort_field='type', export=lambda o: o.get_type_display()),
        Column('issued_at', 'الإصدار', filter='none', align='end', sort_field='issued_at',
               export=lambda o: pdf_datetime(o.issued_at)),
        Column('revoked', 'ملغاة', filter='select', cast='bool', sort_field='revoked',
               sub=lambda o: o.revoke_reason,
               options=[{'value': '1', 'label': 'ملغاة'}, {'value': '0', 'label': 'سارية'}],
               export=lambda o: 'ملغاة' if o.revoked else 'سارية'),
        Column('actions', '', filter='none', exportable=False),
    ]

    def get_base_queryset(self):
        queryset = Certificate.objects.select_related('event', 'result')
        user = self.request.user
        if user.is_global:
            return queryset.order_by('-issued_at')
        query = Q(employee_file_number=user.employee_file_number)
        if user.has_any(Caps.TRAINING_ASSESSMENT, Caps.TRAINING_OPERATIONS,
                        Caps.TRAINING_RESULTS_ENTER, Caps.TRAINING_REGISTRATIONS):
            query |= Q(event__in=scoped_events(user)) | Q(event__isnull=True)
        return queryset.filter(query).distinct().order_by('-issued_at')

    def get_row_actions(self, obj):
        user = self.request.user
        can_print_revoked = user.is_global or user.has_cap(Caps.TRAINING_APPROVE)
        actions = []
        if not obj.revoked or can_print_revoked:
            actions.append({'label': 'طباعة', 'icon': 'print', 'target': '_blank',
                            'url': reverse('training:certificate_pdf', args=[obj.pk])})
        if (not obj.revoked and user.has_cap(Caps.TRAINING_APPROVE)
                and event_in_scope(user, obj.event)):
            actions.append({'label': 'إلغاء', 'icon': 'ban', 'tone': 'danger',
                            'modal': True,
                            'url': reverse('training:certificate_revoke', args=[obj.pk])})
        return actions

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='النتائج والشهادات', page_subtitle='إصدار الشهادات والتحقق منها',
                       page_icon='award', table_quick_filters=results_sections('certificates'),
                       page_actions=[{'label': 'التحقق من شهادة', 'icon': 'shield',
                                      'url': reverse('training:certificate_verify')}])
        return context


class MyCertificatesView(CertificateListView):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    capability = None

    def get_base_queryset(self):
        return Certificate.objects.select_related('event').filter(
            employee_file_number=self.request.user.employee_file_number).order_by('-issued_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title='شهاداتي التدريبية', page_subtitle='كل شهادات الحضور والاجتياز الخاصة بك')
        return context


class CertificatePdfView(CapabilityRequiredMixin, View):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)

    def get(self, request, pk):
        certificate = get_object_or_404(Certificate.objects.select_related('event', 'result'), pk=pk)
        user = request.user
        is_owner = certificate.employee_file_number == user.employee_file_number
        allowed = user.is_global or is_owner
        if not allowed and user.has_any(Caps.TRAINING_ASSESSMENT, Caps.TRAINING_OPERATIONS,
                                        Caps.TRAINING_RESULTS_ENTER, Caps.TRAINING_REGISTRATIONS):
            allowed = certificate.event_id is None or event_in_scope(user, certificate.event)
        if not allowed:
            raise PermissionDenied
        if certificate.revoked and not (user.is_global or user.has_cap(Caps.TRAINING_APPROVE)):
            raise PermissionDenied('الشهادة ملغاة ولا يمكن تحميلها.')
        audit(actor=user, action='CertificatePrinted', module='training', entity='Certificate',
              entity_id=certificate.pk, details=certificate.code, request=request)
        verification_url = request.build_absolute_uri(
            reverse('training:certificate_verify') + '?' + urlencode({'code': certificate.code}))
        content = build_certificate_pdf(certificate, verification_url=verification_url)
        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = (
            f'inline; filename="certificate-{certificate.code}.pdf"')
        return response


class EventCertificatesPdfView(CapabilityRequiredMixin, View):
    """ملف PDF واحد يضم كل شهادات الحدث غير الملغاة — صفحة لكل شهادة."""
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)

    def get(self, request, pk):
        event = get_object_or_404(TrainingEvent, pk=pk)
        user = request.user
        allowed = user.is_global or (
            user.has_any(Caps.TRAINING_ASSESSMENT, Caps.TRAINING_OPERATIONS,
                         Caps.TRAINING_RESULTS_ENTER, Caps.TRAINING_REGISTRATIONS,
                         Caps.TRAINING_APPROVE, Caps.TRAINING_EVENTS)
            and event_in_scope(user, event))
        if not allowed:
            raise PermissionDenied
        certificates = list(
            Certificate.objects.filter(group__event=event, revoked=False)
            .select_related('event', 'result').order_by('employee_name', 'code'))
        if not certificates:
            messages.error(request, 'لا توجد شهادات صادرة غير ملغاة لهذا الحدث بعد.')
            return redirect(f"{reverse('training:event_detail', args=[event.pk])}?tab=results&section=certificates")
        audit(actor=user, action='CertificatesPrinted', module='training', entity='TrainingEvent',
              entity_id=event.pk, details=f'{event.code} · {len(certificates)} شهادة', request=request)
        content = build_certificates_pdf(
            certificates,
            verification_url_for=lambda cert: request.build_absolute_uri(
                reverse('training:certificate_verify') + '?' + urlencode({'code': cert.code})))
        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="certificates-{event.code}.pdf"'
        return response


class CertificateRevokeView(CapabilityRequiredMixin, TemplateView):
    capability = Caps.TRAINING_APPROVE
    template_name = 'training/certificate_revoke.html'
    fragment_template = 'training/partials/certificate_revoke_fragment.html'

    def dispatch(self, request, *args, **kwargs):
        if is_modal_request(request):
            self.template_name = self.fragment_template
        return super().dispatch(request, *args, **kwargs)

    def get_certificate(self):
        certificate = get_object_or_404(
            Certificate.objects.select_related('event', 'group', 'result'), pk=self.kwargs['pk'])
        if not event_in_scope(self.request.user, certificate.event):
            raise PermissionDenied('هذه الشهادة خارج نطاق صلاحيتك التنظيمية.')
        return certificate

    def _back_url(self, request):
        return (safe_redirect_target(request, request.GET.get('next') or request.POST.get('next'), '')
                or reverse('training:certificates'))

    def get_context_data(self, **kwargs):
        certificate = self.get_certificate()
        context = super().get_context_data(**kwargs)
        context.update(
            certificate=certificate,
            page_title='إلغاء شهادة',
            page_subtitle=f'{certificate.code} · {certificate.employee_name}',
            page_icon='ban',
            back_url=self._back_url(self.request),
            back_label='رجوع' if self.request.GET.get('next') else 'الشهادات',
            next_url=self.request.GET.get('next', ''),
        )
        context.setdefault('form_error', '')
        return context

    def post(self, request, pk):
        certificate = self.get_certificate()
        if certificate.revoked:
            messages.error(request, 'الشهادة ملغاة بالفعل.')
            return modal_done(request, self._back_url(request))
        reason = request.POST.get('reason', '').strip()
        if not reason:
            if is_modal_request(request):
                self.template_name = self.fragment_template
                return self.render_to_response(
                    self.get_context_data(form_error='سبب إلغاء الشهادة مطلوب.'))
            messages.error(request, 'سبب إلغاء الشهادة مطلوب.')
            return redirect('training:certificate_revoke', pk=certificate.pk)
        certificate.revoked = True
        certificate.revoke_reason = reason[:400]
        certificate.revoked_by = request.user.username
        certificate.revoked_at = timezone.now()
        from .operations import sync_pending_certificate
        with transaction.atomic():
            certificate.save(update_fields=['revoked', 'revoke_reason', 'revoked_by', 'revoked_at'])
            sync_pending_certificate(certificate)
        employee_user = User.objects.filter(
            employee_file_number=certificate.employee_file_number).first()
        if employee_user:
            notify(employee_user, f'إلغاء شهادة: {certificate.program_name}', reason,
                   reverse('training:my_certificates'), category='Warning', module='training',
                   subject_type='Certificate', subject_id=certificate.pk)
        audit(actor=request.user, action='CertificateRevoked', module='training',
              entity='Certificate', entity_id=certificate.pk,
              details=f'{certificate.code}: {reason}', request=request, severity='warning')
        messages.success(request, 'تم إلغاء الشهادة وتسجيل السبب.')
        return modal_done(request, self._back_url(request))
