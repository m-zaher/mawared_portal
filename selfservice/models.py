from django.conf import settings
from django.db import models
from django.utils import timezone

from core.models import BaseModel


class RequestType(models.Model):
    code = models.CharField('الكود', max_length=30, unique=True)
    name = models.CharField('الاسم', max_length=120)
    description = models.CharField('الوصف', max_length=255, blank=True)
    icon = models.CharField('الأيقونة', max_length=30, default='file')
    approver_role = models.CharField('الدور المسؤول عن الاعتماد', max_length=40)
    sla_days = models.PositiveSmallIntegerField('مدة الإنجاز (أيام)', default=3)
    is_active = models.BooleanField('نشط', default=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'نوع طلب'
        verbose_name_plural = 'أنواع الطلبات'

    def __str__(self) -> str:
        return self.name


class ServiceRequestQuerySet(models.QuerySet):
    def pending(self):
        return self.filter(status=ServiceRequest.SUBMITTED)

    def pending_for(self, user):
        queryset = self.pending()
        if user.is_global:
            return queryset
        if not user.org_unit_id:
            return queryset.none()
        return queryset.filter(requester__org_unit_id=user.org_unit_id)


class ServiceRequest(BaseModel):
    DRAFT = 'Draft'
    SUBMITTED = 'Submitted'
    RETURNED = 'Returned'
    APPROVED = 'Approved'
    REJECTED = 'Rejected'
    CLOSED = 'Closed'
    CANCELLED = 'Cancelled'
    STATUS_CHOICES = [
        (DRAFT, 'مسودة'),
        (SUBMITTED, 'بانتظار الاعتماد'),
        (RETURNED, 'معاد للتعديل'),
        (APPROVED, 'معتمد'),
        (REJECTED, 'مرفوض'),
        (CLOSED, 'مغلق'),
        (CANCELLED, 'مسحوب'),
    ]

    LOW = 'Low'
    NORMAL = 'Normal'
    HIGH = 'High'
    PRIORITY_CHOICES = [(LOW, 'منخفضة'), (NORMAL, 'عادية'), (HIGH, 'عالية')]

    number = models.CharField('رقم الطلب', max_length=20, unique=True, blank=True)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='service_requests',
        verbose_name='مقدّم الطلب',
    )
    request_type = models.ForeignKey(RequestType, on_delete=models.PROTECT, related_name='requests', verbose_name='نوع الطلب')
    subject = models.CharField('الموضوع', max_length=200)
    details = models.TextField('التفاصيل')
    priority = models.CharField('الأولوية', max_length=10, choices=PRIORITY_CHOICES, default=NORMAL)
    status = models.CharField('الحالة', max_length=20, choices=STATUS_CHOICES, default=DRAFT, db_index=True)
    current_role = models.CharField('الدور الحالي', max_length=40, blank=True)
    submitted_at = models.DateTimeField('تاريخ التقديم', null=True, blank=True)
    decided_at = models.DateTimeField('تاريخ البت', null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='decided_requests',
    )

    objects = ServiceRequestQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['requester', 'status']),
        ]
        verbose_name = 'طلب خدمة'
        verbose_name_plural = 'طلبات الخدمات'

    def __str__(self) -> str:
        return f'{self.number} · {self.subject}'

    def save(self, *args, **kwargs):
        creating = self._state.adding
        super().save(*args, **kwargs)
        if creating and not self.number:
            self.number = f'SR-{timezone.now():%Y}-{self.pk:05d}'
            super().save(update_fields=['number'])

    @property
    def status_label(self) -> str:
        return dict(self.STATUS_CHOICES).get(self.status, self.status)

    @property
    def status_tone(self) -> str:
        return {
            'Draft': 'muted', 'Submitted': 'info', 'Returned': 'warn',
            'Approved': 'ok', 'Rejected': 'danger', 'Closed': 'muted', 'Cancelled': 'muted',
        }.get(self.status, 'muted')

    @property
    def priority_label(self) -> str:
        return dict(self.PRIORITY_CHOICES).get(self.priority, self.priority)

    @property
    def priority_tone(self) -> str:
        return {'Low': 'muted', 'Normal': 'info', 'High': 'danger'}.get(self.priority, 'muted')

    @property
    def is_editable(self) -> bool:
        return self.status in {self.DRAFT, self.RETURNED}

    @property
    def is_open(self) -> bool:
        return self.status in {self.DRAFT, self.SUBMITTED, self.RETURNED, self.APPROVED}


class RequestHistory(models.Model):
    request = models.ForeignKey(ServiceRequest, on_delete=models.CASCADE, related_name='history')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    action = models.CharField('الإجراء', max_length=40)
    from_status = models.CharField('من حالة', max_length=20, blank=True)
    to_status = models.CharField('إلى حالة', max_length=20, blank=True)
    note = models.CharField('ملاحظات', max_length=1000, blank=True)
    at = models.DateTimeField('التاريخ', auto_now_add=True, db_index=True)

    @property
    def from_status_label(self):
        return dict(ServiceRequest.STATUS_CHOICES).get(self.from_status, self.from_status)

    @property
    def to_status_label(self):
        return dict(ServiceRequest.STATUS_CHOICES).get(self.to_status, self.to_status)

    class Meta:
        ordering = ['at']
        verbose_name = 'سجل طلب'
        verbose_name_plural = 'سجلات الطلبات'

    def __str__(self) -> str:
        return f'{self.request_id} · {self.action}'
