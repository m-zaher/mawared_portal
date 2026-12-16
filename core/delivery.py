from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import Notification

MAX_ATTEMPTS = 3
INTERNAL_CHANNELS = {'Portal', 'EmployeeApp'}


@transaction.atomic
def deliver(notification: Notification) -> bool:
    """يحاول تسليم إشعار واحد ويسجل النتيجة والمحاولات على الصف نفسه."""
    current = Notification.objects.select_for_update().get(pk=notification.pk)
    notification.status, notification.attempts = current.status, current.attempts
    notification.error, notification.sent_at = current.error, current.sent_at
    if current.status == 'Sent':
        return True
    if current.attempts >= MAX_ATTEMPTS:
        return False
    notification.title, notification.body = current.title, current.body
    notification.channel, notification.user = current.channel, current.user
    notification.attempts += 1
    channel = (notification.channel or 'Portal').strip()
    error = ''
    if channel in INTERNAL_CHANNELS:
        success = True
    elif channel == 'Email':
        address = (getattr(notification.user, 'email', '') or '').strip()
        if not address:
            success = False
            error = 'لا يوجد بريد إلكتروني مسجل للمستلم.'
        else:
            try:
                send_mail(
                    notification.title,
                    notification.body or notification.title,
                    getattr(settings, 'DEFAULT_FROM_EMAIL', 'no-reply@mawared.local'),
                    [address],
                    fail_silently=False,
                )
                success = True
            except Exception as exc:  # فشل مزود البريد يُسجل على الصف لإتاحة إعادة المحاولة.
                success = False
                error = str(exc)
    else:
        success = False
        error = f'قناة إرسال غير مهيأة: {channel}'
    notification.status = 'Sent' if success else 'Failed'
    notification.error = error[:900]
    notification.sent_at = timezone.now() if success else None
    notification.save(update_fields=['attempts', 'status', 'error', 'sent_at'])
    return success


def deliver_pending(limit: int = 100) -> tuple[int, int]:
    rows = Notification.objects.filter(
        status='Pending', attempts__lt=MAX_ATTEMPTS,
    ).exclude(channel__in=INTERNAL_CHANNELS).order_by('at')[:limit]
    sent = failed = 0
    for row in rows:
        if deliver(row):
            sent += 1
        else:
            failed += 1
    return sent, failed
