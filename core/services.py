from ipaddress import ip_address
import logging
import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .models import AuditLog, Notification, NotificationTemplate

logger = logging.getLogger(__name__)


def client_ip(request) -> str | None:
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '') if getattr(settings, 'TRUST_X_FORWARDED_FOR', False) else ''
    candidate = forwarded.split(',')[0].strip() if forwarded else request.META.get('REMOTE_ADDR', '')
    try:
        return str(ip_address(candidate))
    except ValueError:
        return None


def safe_redirect_target(request, candidate: str, default: str) -> str:
    """يعيد مسارًا داخليًا آمنًا فقط، ويمنع إعادة التوجيه إلى نطاق خارجي."""
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        {request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return default


def audit(
    *,
    actor=None,
    action: str,
    entity: str = '',
    entity_id='',
    details: str = '',
    username: str = '',
    request=None,
    module: str = '',
    severity: str = 'info',
    old_values: dict | None = None,
    new_values: dict | None = None,
    method: str = '',
    path: str = '',
    status_code: int | None = None,
    duration_ms: int | None = None,
) -> AuditLog:
    if actor is not None and not getattr(actor, 'is_authenticated', False):
        actor = None
    request = request
    return AuditLog.objects.create(
        actor=actor,
        username=username or getattr(actor, 'username', ''),
        action=action,
        module=module or (request.resolver_match.app_name if request and request.resolver_match else ''),
        entity=entity,
        entity_id=str(entity_id or ''),
        details=(details or '')[:2000],
        old_values=old_values or {},
        new_values=new_values or {},
        severity=severity,
        ip=client_ip(request) if request is not None else None,
        user_agent=(request.META.get('HTTP_USER_AGENT', '')[:400] if request else ''),
        method=method or (request.method if request else ''),
        path=path or (request.path[:500] if request else ''),
        status_code=status_code,
        duration_ms=duration_ms,
        request_id=(getattr(request, 'request_id', '') if request else ''),
    )


def safe_internal_url(url: str) -> str:
    """يقبل المسارات الداخلية فقط لمنع أي إعادة توجيه أو روابط خارجية في الإشعارات."""
    if not url or not url.startswith('/') or url.startswith('//') or '\\' in url:
        return ''
    return url


def render_notification_text(text: str, context: dict) -> str:
    """Replace named values only; templates cannot execute tags or access attributes."""
    def replace(match):
        key = (match.group(1) or match.group(2)).strip()
        if key not in context:
            raise ValueError(f'Missing notification variable: {key}')
        return str(context[key])
    return re.sub(r'\{\{\s*(\w+)\s*\}\}|(?<!\{)\{(\w+)\}(?!\})', replace, text)


@transaction.atomic
def notify(
    user,
    title: str,
    body: str = '',
    url: str = '',
    category: str = 'Info',
    *,
    module: str = '',
    action_label: str = '',
    required_action: str = '',
    recipient_reason: str = '',
    aggregate_key: str = '',
    subject_type: str = '',
    subject_id: str = '',
    actor_username: str = '',
    template_code: str = '',
    context: dict | None = None,
) -> Notification:
    url = safe_internal_url(url)
    category = {'Warning': 'System', 'task': 'Info', 'Success': 'Info',
                'request': 'Action'}.get(category, category)
    if category not in dict(Notification.CATEGORY_CHOICES):
        raise ValueError('Unknown notification category')
    channel = 'Portal'
    if template_code:
        template = NotificationTemplate.objects.filter(code=template_code, is_active=True).first()
        if template:
            try:
                rendered_title = render_notification_text(template.subject, context or {})
                rendered_body = render_notification_text(template.body, context or {})
                if template.channel not in dict(Notification.CHANNEL_CHOICES):
                    raise ValueError('Unknown notification channel')
            except ValueError:
                # A misconfigured optional template must not abort the business action.
                logger.warning('Notification template %s is invalid; using the default portal message.', template_code)
            else:
                title, body, channel = rendered_title, rendered_body, template.channel
    title, body = title[:200], body[:1000]
    now = timezone.now()
    if aggregate_key:
        # Serialize producers for one recipient, including the first insertion.
        get_user_model().objects.select_for_update().get(pk=user.pk)
        existing = Notification.objects.filter(
            user=user, channel=channel, aggregate_key=aggregate_key,
            completed_at__isnull=True, archived_at__isnull=True,
        ).first()
        if existing:
            existing.title = title
            existing.body = body
            existing.url = url
            existing.category = category
            existing.occurrences += 1
            existing.last_at = timezone.now()
            existing.actor_username = actor_username
            existing.read_at = None
            existing.required_action = required_action[:300]
            existing.action_label = action_label[:80]
            existing.recipient_reason = recipient_reason[:300]
            existing.status = 'Sent' if channel in {'Portal', 'EmployeeApp'} else 'Pending'
            existing.attempts = 0
            existing.error = ''
            existing.sent_at = now if channel in {'Portal', 'EmployeeApp'} else None
            existing.module = module
            existing.subject_type = subject_type
            existing.subject_id = str(subject_id or '')
            existing.template_code = template_code
            existing.save(update_fields=[
                'title', 'body', 'url', 'category', 'occurrences', 'last_at', 'actor_username',
                'read_at', 'required_action', 'action_label', 'recipient_reason', 'status', 'attempts',
                'error', 'sent_at', 'module', 'subject_type', 'subject_id', 'template_code',
            ])
            return existing
    return Notification.objects.create(
        user=user,
        title=title,
        body=body[:1000],
        url=url,
        category=category,
        module=module,
        action_label=action_label,
        required_action=required_action[:300],
        recipient_reason=recipient_reason[:300],
        aggregate_key=aggregate_key,
        subject_type=subject_type,
        subject_id=str(subject_id or ''),
        actor_username=actor_username,
        last_at=timezone.now(),
        template_code=template_code, channel=channel,
        status='Sent' if channel in {'Portal', 'EmployeeApp'} else 'Pending',
        sent_at=now if channel in {'Portal', 'EmployeeApp'} else None,
    )


def complete_notifications(subject_type: str, subject_id, *, users=None) -> int:
    notifications = Notification.objects.filter(
        subject_type=subject_type, subject_id=str(subject_id), category__in=['Action', 'Queue', 'Escalation'],
        completed_at__isnull=True,
    )
    if users is not None:
        notifications = notifications.filter(user__in=users)
    return notifications.update(completed_at=timezone.now())


def notify_role(role_code: str, title: str, body: str = '', url: str = '', category: str = 'Info', **kwargs) -> int:
    users = list(get_user_model().objects.filter(roles__code=role_code, is_active=True).distinct())
    for user in users:
        notify(user, title, body, url, category, **kwargs)
    return len(users)


def notify_many(users, title: str, body: str = '', url: str = '', category: str = 'Info', **kwargs) -> int:
    count = 0
    for user in users:
        notify(user, title, body, url, category, **kwargs)
        count += 1
    return count
