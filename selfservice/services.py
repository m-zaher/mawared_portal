from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.permissions import Caps
from core.services import audit, notify, notify_role
from workflow import services as workflow
from workflow.models import Task

from .models import RequestHistory, ServiceRequest


def can_view(user, request_obj: ServiceRequest) -> bool:
    if request_obj.requester_id == user.id:
        return True
    if not user.has_cap(Caps.REQUEST_MANAGE):
        return False
    return user.is_global or (
        user.org_unit_id is not None and request_obj.requester.org_unit_id == user.org_unit_id
    )


def can_decide(user, request_obj: ServiceRequest) -> bool:
    if not user.has_cap(Caps.REQUEST_MANAGE) or request_obj.status != ServiceRequest.SUBMITTED:
        return False
    return user.is_global or (
        user.org_unit_id is not None and request_obj.requester.org_unit_id == user.org_unit_id
    )


def submit_request(request_obj: ServiceRequest, user, http_request=None) -> ServiceRequest:
    with transaction.atomic():
        request_obj = ServiceRequest.objects.select_for_update().select_related('request_type', 'requester').get(pk=request_obj.pk)
        if request_obj.requester_id != user.id:
            raise ValidationError('لا يمكنك تقديم طلب لا يخصك.')
        if request_obj.status not in {ServiceRequest.DRAFT, ServiceRequest.RETURNED}:
            raise ValidationError('لا يمكن تقديم هذا الطلب في حالته الحالية.')

        previous = request_obj.status
        request_obj.status = ServiceRequest.SUBMITTED
        request_obj.submitted_at = timezone.now()
        request_obj.decided_at = None
        request_obj.decided_by = None
        request_obj.current_role = request_obj.request_type.approver_role
        request_obj.save()

        RequestHistory.objects.create(
            request=request_obj, actor=user, action='تم التقديم',
            from_status=previous, to_status=request_obj.status, note='',
        )
        workflow.open_task(
            title=f'اعتماد الطلب {request_obj.number}',
            entity_type='ServiceRequest',
            entity_id=request_obj.pk,
            role=request_obj.current_role,
            requester=user,
            description=request_obj.subject,
            due_at=timezone.now() + timezone.timedelta(days=request_obj.request_type.sla_days),
            priority=request_obj.priority,
        )
        notify_role(
            request_obj.current_role,
            'طلب جديد بانتظار الاعتماد',
            f'{request_obj.number} — {request_obj.subject}',
            f'/requests/{request_obj.pk}/',
            'request',
        )
        audit(actor=user, action='RequestSubmitted', entity='ServiceRequest', entity_id=request_obj.pk, request=http_request)
    return request_obj


def decide_request(request_obj: ServiceRequest, user, decision: str, note: str = '', http_request=None) -> ServiceRequest:
    if decision not in {'approve', 'reject', 'return'}:
        raise ValidationError('إجراء غير معروف.')
    with transaction.atomic():
        request_obj = ServiceRequest.objects.select_for_update().select_related('request_type', 'requester').get(pk=request_obj.pk)
        if not can_decide(user, request_obj):
            raise ValidationError('لا تملك صلاحية اعتماد هذا الطلب.')

        previous = request_obj.status
        if decision == 'approve':
            request_obj.status = ServiceRequest.APPROVED
            action = 'تم الاعتماد'
        elif decision == 'reject':
            request_obj.status = ServiceRequest.REJECTED
            action = 'تم الرفض'
        else:
            request_obj.status = ServiceRequest.RETURNED
            action = 'إعادة للتعديل'

        request_obj.decided_at = timezone.now()
        request_obj.decided_by = user
        request_obj.current_role = ''
        request_obj.save()
        RequestHistory.objects.create(
            request=request_obj, actor=user, action=action,
            from_status=previous, to_status=request_obj.status, note=note,
        )
        workflow.close_for_entity('ServiceRequest', request_obj.pk)
        notify(
            request_obj.requester,
            f'تحديث على الطلب {request_obj.number}',
            f'{action} — {request_obj.subject}',
            f'/requests/{request_obj.pk}/',
            'request',
        )
        audit(actor=user, action=f'Request{decision.title()}', entity='ServiceRequest', entity_id=request_obj.pk,
              details=note, request=http_request)
    return request_obj


def withdraw_request(request_obj: ServiceRequest, user, http_request=None) -> ServiceRequest:
    with transaction.atomic():
        request_obj = ServiceRequest.objects.select_for_update().select_related('request_type').get(pk=request_obj.pk)
        if request_obj.requester_id != user.id:
            raise ValidationError('لا يمكنك سحب طلب لا يخصك.')
        if request_obj.status not in {ServiceRequest.DRAFT, ServiceRequest.SUBMITTED}:
            raise ValidationError('لا يمكن سحب الطلب بعد صدور قرار عليه.')
        previous = request_obj.status
        request_obj.status = ServiceRequest.CANCELLED
        request_obj.current_role = ''
        request_obj.decided_at = timezone.now()
        request_obj.save(update_fields=['status', 'current_role', 'decided_at', 'updated_at'])
        RequestHistory.objects.create(
            request=request_obj, actor=user, action='تم سحب الطلب',
            from_status=previous, to_status=request_obj.status, note='',
        )
        workflow.close_for_entity('ServiceRequest', request_obj.pk, status=Task.CANCELLED)
        audit(actor=user, action='RequestWithdrawn', entity='ServiceRequest',
              entity_id=request_obj.pk, request=http_request, severity='warning')
    return request_obj


def close_request(request_obj: ServiceRequest, user, http_request=None) -> ServiceRequest:
    with transaction.atomic():
        request_obj = ServiceRequest.objects.select_for_update().get(pk=request_obj.pk)
        if request_obj.requester_id != user.id:
            raise ValidationError('لا يمكنك إغلاق طلب لا يخصك.')
        if request_obj.status != ServiceRequest.APPROVED:
            raise ValidationError('لا يمكن إغلاق الطلب قبل اعتماده.')
        previous = request_obj.status
        request_obj.status = ServiceRequest.CLOSED
        request_obj.save(update_fields=['status', 'updated_at'])
        RequestHistory.objects.create(
            request=request_obj, actor=user, action='تم الإغلاق',
            from_status=previous, to_status=request_obj.status, note='',
        )
        audit(actor=user, action='RequestClosed', entity='ServiceRequest', entity_id=request_obj.pk, request=http_request)
    return request_obj
