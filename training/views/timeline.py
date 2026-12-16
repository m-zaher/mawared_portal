from datetime import datetime, timezone as dt_timezone

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.generic import TemplateView

from accounts.permissions import Caps, CapabilityRequiredMixin
from core.models import AuditLog, Notification

from ..access import plan_in_scope
from ..models import NeedsSurveyUnit, NominationRequest, Statuses, TrainingNeed, TrainingPlan

_SORT_MAX = datetime.max.replace(tzinfo=dt_timezone.utc)

AUDIT_ACTION_LABELS = {
    'Create': 'إنشاء', 'Update': 'تعديل', 'Delete': 'حذف', 'Submit': 'إرسال',
    'Approve': 'اعتماد', 'Reject': 'رفض', 'Return': 'إرجاع', 'Cancel': 'إلغاء',
    'Send': 'إرسال', 'Publish': 'نشر', 'Close': 'إغلاق', 'Reopen': 'إعادة فتح',
    'Assign': 'إسناد', 'Delegate': 'تفويض', 'Revoke': 'سحب',
    'Convert': 'تحويل', 'Complete': 'إنجاز', 'Claim': 'استلام', 'Release': 'تحرير',
    'Copy': 'نسخ', 'Deactivate': 'إيقاف', 'Activate': 'تفعيل',
    'SurveyRequestCreated': 'إنشاء',
    'SurveyRequestUpdated': 'تعديل',
    'SurveyRequestDeleted': 'حذف',
    'SurveyRequestSubmitted': 'إرسال',
    'SurveyRequestApproved': 'اعتماد',
    'SurveyRequestReturned': 'إرجاع',
    'SurveyUnitAssigneeChanged': 'تغيير مسؤول الوحدة',
    'SurveyUnitNoNeeds': 'تسجيل عدم وجود احتياجات',
    'SurveyUnitReopened': 'إعادة فتح',
    'NeedsDelegationCreated': 'إنشاء',
    'NeedsDelegationRemoved': 'سحب',
    'NeedApprove': 'اعتماد',
    'NeedReturn': 'إرجاع',
    'NeedExclude': 'استبعاد',
    'NeedReviewUndone': 'التراجع عن المراجعة',
    'NeedResubmitted': 'إعادة إرسال',
    'NeedAddedToPlan': 'إضافة إلى خطة',
    'NeedReviewReordered': 'إعادة ترتيب للمراجعة',
    'SurveyCycleDeleted': 'حذف',
    'SurveyOpen': 'فتح',
    'SurveyClose': 'إغلاق',
    'NeedsLookupSaved': 'حفظ',
    'NeedsLookupDeleted': 'حذف',
}

GENERIC_AUDIT_ACTIONS = {
    'Create', 'Update', 'Delete', 'Submit', 'Approve', 'Reject', 'Return',
    'Cancel', 'Send', 'Publish', 'Close', 'Reopen', 'Assign', 'Delegate',
    'Revoke', 'Convert', 'Complete', 'Claim', 'Release', 'Copy',
    'Deactivate', 'Activate',
}

ENTITY_LABELS = {
    'TrainingNeed': 'الاحتياج',
    'NeedsSurveyUnit': 'وحدة الحصر',
    'NeedsSurveyRequest': 'طلب الحصر',
    'NeedsSurveyCycle': 'عملية الحصر',
    'NeedsSurveyDelegation': 'تفويض الاحتياجات',
    'TrainingPlan': 'الخطة التدريبية',
    'TrainingPlanItem': 'بند الخطة',
    'NominationRequest': 'طلب الترشيح',
    'TrainingEvent': 'الحدث التدريبي',
    'TrainingProgram': 'البرنامج التدريبي',
    'TrainingCategory': 'التصنيف التدريبي',
    'Employee': 'الموظف',
}


def audit_title(entry) -> str:
    label = AUDIT_ACTION_LABELS.get(entry.action, entry.action or 'إجراء')
    entity_label = ENTITY_LABELS.get(entry.entity, '')
    if not entity_label:
        return label
    if entry.action in GENERIC_AUDIT_ACTIONS:
        return f'{label} {entity_label}'
    return f'{entity_label}: {label}'


def make_event(at, title, detail='', actor='', nature='النظام', kind='system',
               recipient='', required_action='', read_at=None, severity='',
               action='', order=0):
    icon = 'bell' if kind == 'notification' else ('clock' if kind == 'event' else 'dot')
    return {
        'at': at, 'title': title, 'detail': detail, 'actor': actor, 'nature': nature,
        'kind': kind, 'recipient': recipient, 'required_action': required_action,
        'read_at': read_at, 'severity': severity, 'icon': icon,
        'action': action, 'order': order,
    }


class TimelineView(CapabilityRequiredMixin, TemplateView):
    any_capabilities = (Caps.TRAINING_VIEW, Caps.TRAINING_SELF)
    template_name = 'training/timeline.html'

    def get_context_data(self, **kwargs):
        kind = self.kwargs['kind']
        pk = self.kwargs['pk']
        user = self.request.user
        subject, title, subtitle, status, next_step, audit_pairs = self._load(kind, pk, user)
        audit_events = self._audit_events(audit_pairs)
        audit_actions = {event['action'] for event in audit_events if event.get('action')}
        events = audit_events
        events += self._notification_events(audit_pairs)
        events += self._lifecycle_events(subject, audit_actions)
        show_names = user.is_global or user.has_cap(Caps.TRAINING_SUPERVISE)
        for event in events:
            if event['kind'] == 'notification' and event['recipient'] and not show_names:
                event['recipient'] = 'أنت' if event['recipient'] == user.username else 'عضو فريق'
        events = self._dedupe_events(events)
        events.sort(key=lambda item: (
            item['at'] is None, item['at'] or _SORT_MAX, item.get('order', 0),
        ))
        context = super().get_context_data(**kwargs)
        back_url = ''
        if kind == 'unit':
            back_url = reverse('training:survey_detail', args=[subject.cycle_id])
        elif kind == 'need':
            back_url = reverse('training:need_detail', args=[subject.pk])
        elif kind == 'plan':
            back_url = reverse('training:plan_detail', args=[subject.pk])
        context.update(
            events=events, kind=kind,
            page_title=title, page_subtitle=subtitle, page_icon='clock',
            subject_status=status, next_step=next_step, back_url=back_url,
        )
        return context

    # ------------------------------------------------------------------ loading

    def _load(self, kind, pk, user):
        if kind == 'unit':
            unit = get_object_or_404(
                NeedsSurveyUnit.objects.select_related('cycle', 'request').prefetch_related('delegations'), pk=pk)
            if not self._can_view_unit(unit, user):
                raise PermissionDenied('هذه الوحدة خارج نطاق صلاحيتك.')
            if unit.no_needs:
                next_step = {
                    'Pending': 'لا توجد احتياجات مسجلة لهذه الوحدة.',
                    'Returned': 'لا توجد احتياجات مسجلة لهذه الوحدة.',
                    'Submitted': 'الطلب بانتظار اعتماد جهة الاعتماد.',
                    'Approved': 'تم اعتماد الطلب وإحالته إلى مراجعة التدريب.',
                }.get(unit.request.status, 'لا إجراء مطلوب.')
            else:
                next_step = {
                    'Pending': 'مطلوب: تسجيل احتياجات الوحدة وإرسالها ضمن الطلب.',
                    'Returned': 'مطلوب: مراجعة سبب الإرجاع واستكمال احتياجات الوحدة.',
                    'Submitted': 'الطلب بانتظار اعتماد جهة الاعتماد.',
                    'Approved': 'تم اعتماد الطلب وإحالة الاحتياجات إلى مراجعة التدريب.',
                }.get(unit.request.status, 'راجع حالة الطلب.')
            return (unit, f'سجل وحدة: {unit.org_unit_name}',
                    f'{unit.cycle.name} · {unit.org_unit_code}',
                    unit.request.get_status_display(), next_step,
                    [('NeedsSurveyUnit', str(unit.pk)), ('NeedsSurveyUnit', unit.org_unit_code),
                     ('NeedsSurveyRequest', str(unit.request_id))])
        if kind == 'need':
            need = get_object_or_404(
                TrainingNeed.objects.select_related('cycle', 'proposed_program', 'created_by')
                .prefetch_related('plan_links__plan_item__plan__created_by'), pk=pk)
            if not self._can_view_need(need, user):
                raise PermissionDenied('هذا الاحتياج خارج نطاق صلاحيتك.')
            next_step = {
                Statuses.DRAFT: 'مطلوب: استكمال بيانات الاحتياج وإرساله للمراجعة.',
                Statuses.NEED_RETURNED: 'مطلوب: تعديل الاحتياج وفق ملاحظة المراجعة ثم إعادة إرساله.',
                Statuses.NEED_INQUIRY: 'مطلوب: الرد على الاستفسار ثم إعادة الإرسال.',
                Statuses.NEED_SENT: 'مطلوب: اعتماد مدير الجهة ثم إحالة الاحتياج لمراجعة التدريب.',
                Statuses.NEED_PENDING_REVIEW: 'مطلوب: مراجعة الاحتياج من فريق التدريب.',
                Statuses.APPROVED: 'مكتمل: الاحتياج معتمد وجاهز لإدراجه في الخطة.',
                Statuses.NEED_CONVERTED: 'مكتمل: الاحتياج مرتبط ببند خطة تدريبية.',
                Statuses.NEED_PLANNED_EXECUTION: 'الاحتياج مخطط للتنفيذ ضمن مجموعة حدث تدريبي.',
                Statuses.NEED_EXECUTED: 'مكتمل: تم تنفيذ الحدث المرتبط بالاحتياج.',
                Statuses.NEED_EXCLUDED: 'مغلق: استُبعد الاحتياج بقرار من مراجع التدريب.',
            }.get(need.status, 'راجع حالة الاحتياج.')
            return (need, f'سجل الاحتياج: {need.title}',
                    f'{need.code} · {need.cycle.name}',
                    need.get_status_display(), next_step,
                    [('TrainingNeed', str(need.pk)), ('TrainingNeed', need.code)])
        if kind == 'plan':
            if not user.has_cap(Caps.TRAINING_VIEW):
                raise PermissionDenied('لا تملك صلاحية عرض الخطط التدريبية.')
            plan = get_object_or_404(
                TrainingPlan.objects.prefetch_related('items__need_links__need'), pk=pk)
            if not plan_in_scope(user, plan):
                raise PermissionDenied('هذه الخطة خارج نطاق صلاحيتك التنظيمية.')
            next_step = ('الخطة معتمدة — يمكن متابعة التنفيذ.' if plan.status == Statuses.APPROVED
                         else 'أكمل بنود الخطة ثم أرسلها للاعتماد.')
            return (plan, f'سجل الخطة: {plan.name}',
                    f'{plan.code} · {plan.year}', plan.get_status_display(), next_step,
                    [('TrainingPlan', str(plan.pk)), ('TrainingPlan', plan.code)])
        if kind == 'nomination':
            request = get_object_or_404(
                NominationRequest.objects.select_related('event', 'target_unit')
                .prefetch_related('delegates', 'delegates__jobs'), pk=pk)
            if not self._can_view_nomination(request, user):
                raise PermissionDenied('طلب الترشيح هذا خارج نطاق صلاحيتك.')
            next_step = ('بانتظار ترشيح المتبقي أو تفويضه.' if request.status == Statuses.OPEN
                         else 'لا إجراء مطلوب.')
            return (request, f'سجل الترشيح: {request.org_unit_name}',
                    f'{request.event.name} · المطلوب {request.requested_count}',
                    dict(request._meta.get_field('status').choices).get(request.status, request.status),
                    next_step,
                    [('NominationRequest', str(request.pk))])
        raise PermissionDenied('نوع السجل الزمني غير مدعوم.')

    # ------------------------------------------------------------------ events

    def _audit_events(self, pairs):
        entities = {entity for entity, _ in pairs}
        ids = {entity_id for _, entity_id in pairs}
        # نأخذ أحدث 500 حدث ثم نرتّبها تصاعديًا مع بقية السجل؛ أخذ الأقدم
        # كان يحذف الأحداث الحديثة عند تجاوز الحد.
        rows = AuditLog.objects.select_related('actor').filter(
            entity__in=entities, entity_id__in=ids,
        ).order_by('-at')[:500]
        identity = set(pairs)
        return [
            make_event(row.at, audit_title(row), row.details,
                       row.username or (row.actor.display_name if row.actor else ''),
                       'إجراء', kind='event', severity=row.severity,
                       action=row.action)
            for row in rows if (row.entity, row.entity_id) in identity
        ]

    def _notification_events(self, pairs):
        entities = {entity for entity, _ in pairs}
        ids = {entity_id for _, entity_id in pairs}
        rows = Notification.objects.select_related('user').filter(
            subject_type__in=entities, subject_id__in=ids,
        ).order_by('-at')[:500]
        identity = set(pairs)
        events = []
        for row in rows:
            if (row.subject_type, row.subject_id) not in identity:
                continue
            events.append(make_event(
                row.last_at or row.at, row.title, row.body, row.actor_username,
                row.get_category_display(), kind='notification',
                recipient=row.user.username, required_action=row.required_action, read_at=row.read_at,
            ))
        return events

    def _lifecycle_events(self, subject, audit_actions=frozenset()):
        events = []
        if isinstance(subject, NeedsSurveyUnit):
            events.append(make_event(subject.request.created_at, 'إنشاء وحدة الحصر',
                                     subject.org_unit_name))
            if subject.started_at:
                events.append(make_event(subject.started_at, 'بدء إدخال الاحتياجات', 'تم فتح الوحدة للإدخال'))
        elif isinstance(subject, TrainingNeed):
            events.extend(self._need_lifecycle_events(subject, audit_actions))
        elif isinstance(subject, TrainingPlan):
            events.append(make_event(subject.created_at, 'إنشاء الخطة', subject.name))
            for item in subject.items.all():
                events.append(make_event(item.created_at, f'بند خطة: {item.title}',
                                         f'العدد المستهدف: {item.target_count}'))
        elif isinstance(subject, NominationRequest):
            events.append(make_event(subject.created_at, 'إنشاء طلب الترشيح',
                                     f'المطلوب {subject.requested_count} من وحدة {subject.org_unit_name}',
                                     subject.manager_name))
            for delegate in subject.delegates.all():
                events.append(make_event(delegate.delegated_at, 'تفويض ترشيحات',
                                         f'فوّض {delegate.delegated_by} الموظف {delegate.full_name} بكوتة {delegate.quota}',
                                         delegate.delegated_by))
                if delegate.expires_at:
                    events.append(make_event(delegate.expires_at, 'انتهاء صلاحية التفويض', delegate.full_name,
                                             delegate.delegated_by))
            if subject.completed_at:
                events.append(make_event(subject.completed_at, 'اكتمال طلب الترشيح',
                                         f'المؤكد {subject.requested_count} من {subject.requested_count}',
                                         subject.completed_by))
            if subject.closed_at:
                events.append(make_event(subject.closed_at, 'إغلاق طلب الترشيح',
                                         subject.close_reason or 'أُغلق الطلب', subject.closed_by))
        return events

    def _need_lifecycle_events(self, need, audit_actions):
        """يستكمل السجل من بيانات الاحتياج نفسها عند غياب حدث تدقيق مطابق.

        الاحتياجات المستوردة أو المزروعة لا تمر دائمًا عبر شاشات الإدخال، فلا
        يوجد لها سجل Create/Review. نعرض المراحل المؤكدة من الحقول والتواريخ
        بدل أن يظهر السجل ناقصًا، مع تجنّب تكرار ما سجّله التدقيق بالفعل.
        """
        events = []
        created_actor = (need.created_by.display_name
                         if need.created_by_id and need.created_by else '')
        if 'Create' not in audit_actions:
            events.append(make_event(
                need.created_at, 'إنشاء الاحتياج', need.title,
                created_actor, 'إجراء' if created_actor else 'النظام',
                kind='event' if created_actor else 'system', order=10))

        if need.submitted_at:
            # في الإنشاء والإرسال يُضبط submitted_at قبل حفظ السجل، فيسبق
            # created_at بجزء من الثانية. نثبّت الترتيب المنطقي للعرض.
            submitted_at = max(need.submitted_at, need.created_at or need.submitted_at)
            if 'NeedResubmitted' not in audit_actions:
                events.append(make_event(
                    submitted_at, 'إرسال الاحتياج للمراجعة', need.title,
                    need.submitted_by, 'إجراء' if need.submitted_by else 'النظام',
                    kind='event' if need.submitted_by else 'system', order=20))
            unit = NeedsSurveyUnit.objects.select_related('request').filter(
                cycle_id=need.cycle_id, org_unit_code=need.org_unit_code).first()
            request_row = unit.request if unit else None
            request_cutoff = (request_row.submitted_at or request_row.reviewed_at
                              if request_row else None)
            if (request_row and request_row.status == 'Approved'
                    and request_row.reviewed_at and request_cutoff
                    and need.submitted_at <= request_cutoff):
                detail = ' · '.join(part for part in (
                    request_row.code, request_row.title) if part)
                events.append(make_event(
                    request_row.reviewed_at,
                    'اعتماد طلب الحصر وإحالة الاحتياج للمراجعة',
                    detail, request_row.reviewed_by, 'اعتماد',
                    kind='event', order=30))

        reviewed_statuses = {
            Statuses.APPROVED, Statuses.NEED_RETURNED, Statuses.NEED_INQUIRY,
            Statuses.NEED_EXCLUDED, Statuses.NEED_CONVERTED,
            Statuses.NEED_PLANNED_EXECUTION, Statuses.NEED_EXECUTED,
        }
        if (need.reviewed_at and need.status in reviewed_statuses
                and not ({'NeedApprove', 'NeedReturn', 'NeedExclude'} & audit_actions)):
            title = {
                Statuses.NEED_RETURNED: 'إرجاع الاحتياج للاستكمال',
                Statuses.NEED_INQUIRY: 'استفسار عن الاحتياج',
                Statuses.NEED_EXCLUDED: 'استبعاد الاحتياج',
            }.get(need.status, 'اعتماد الاحتياج')
            events.append(make_event(
                need.reviewed_at, title, need.review_reason, need.reviewed_by,
                'مراجعة', kind='event', order=40))

        if 'NeedAddedToPlan' not in audit_actions:
            for link in need.plan_links.all():
                plan = link.plan_item.plan
                plan_actor = (plan.created_by.display_name
                              if plan.created_by_id and plan.created_by else '')
                events.append(make_event(
                    link.created_at, 'إضافة الاحتياج إلى خطة',
                    ' · '.join(part for part in (plan.code, link.plan_item.title) if part),
                    plan_actor, 'إجراء' if plan_actor else 'النظام',
                    kind='event' if plan_actor else 'system', order=50))
        return events

    @staticmethod
    def _dedupe_events(events):
        seen = set()
        unique = []
        for event in events:
            key = (event['at'], event['kind'], event['title'],
                   event['detail'], event['actor'])
            if key in seen:
                continue
            seen.add(key)
            unique.append(event)
        return unique

    # ------------------------------------------------------------------ permissions

    @staticmethod
    def _can_view_unit(unit, user):
        if user.is_global or user.has_any(Caps.TRAINING_NEEDS_REVIEW, Caps.TRAINING_SUPERVISE):
            return True
        if user.username == unit.assignee_username:
            return True
        if unit.delegations.filter(username=user.username).exists():
            return True
        return user.in_org_scope(unit.org_unit_code)

    @staticmethod
    def _can_view_need(need, user):
        if user.is_global or user.has_any(Caps.TRAINING_NEEDS_REVIEW, Caps.TRAINING_SUPERVISE):
            return True
        if user.username in {need.draft_owner_username, need.submitted_by}:
            return True
        return user.in_org_scope(need.org_unit_code)

    @staticmethod
    def _can_view_nomination(request, user):
        if user.is_global or user.has_any(
                Caps.TRAINING_NOMINATIONS, Caps.TRAINING_SUPERVISE, Caps.TRAINING_APPROVE):
            return True
        if request.manager_username and request.manager_username == user.username:
            return True
        if request.manager_file_number and request.manager_file_number == user.employee_file_number:
            return True
        if request.delegates.filter(username=user.username).exists():
            return True
        return user.in_org_scope(request.org_unit_code)
