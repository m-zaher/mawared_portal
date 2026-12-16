from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.models import BaseModel


class TaskQuerySet(models.QuerySet):
    OPEN_STATUSES = ('Open', 'InProgress')

    def open(self):
        return self.filter(status__in=self.OPEN_STATUSES)

    def for_user(self, user):
        return self.open().filter(
            Q(assignee=user) | Q(assignee__isnull=True, assignee_role__in=user.role_codes)
        )

    def in_scope(self, user):
        if user.is_global:
            return self
        scope = Q(assignee=user)
        if user.org_unit_id is not None:
            scope |= Q(requester__org_unit_id=user.org_unit_id)
        if user.role_codes:
            scope |= Q(assignee__isnull=True, assignee_role__in=user.role_codes)
        return self.filter(scope)

    def for_entity(self, entity_type: str, entity_id):
        return self.filter(entity_type=entity_type, entity_id=str(entity_id))


class Task(BaseModel):
    OPEN = 'Open'
    IN_PROGRESS = 'InProgress'
    DONE = 'Done'
    CANCELLED = 'Cancelled'
    STATUS_CHOICES = [
        (OPEN, 'مفتوحة'),
        (IN_PROGRESS, 'قيد التنفيذ'),
        (DONE, 'منجزة'),
        (CANCELLED, 'ملغاة'),
    ]

    LOW = 'Low'
    NORMAL = 'Normal'
    HIGH = 'High'
    PRIORITY_CHOICES = [(LOW, 'منخفضة'), (NORMAL, 'عادية'), (HIGH, 'عالية')]

    title = models.CharField('العنوان', max_length=200)
    description = models.CharField('الوصف', max_length=1000, blank=True)
    entity_type = models.CharField('نوع الكيان', max_length=60, blank=True)
    entity_id = models.CharField('معرّف الكيان', max_length=40, blank=True)
    assignee_role = models.CharField('الدور المسؤول', max_length=40, blank=True, db_index=True)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='tasks',
    )
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='requested_tasks',
    )
    status = models.CharField('الحالة', max_length=20, choices=STATUS_CHOICES, default=OPEN, db_index=True)
    priority = models.CharField('الأولوية', max_length=10, choices=PRIORITY_CHOICES, default=NORMAL)
    due_at = models.DateTimeField('تاريخ الاستحقاق', null=True, blank=True, db_index=True)
    completed_at = models.DateTimeField('تاريخ الإنجاز', null=True, blank=True)

    objects = TaskQuerySet.as_manager()

    class Meta:
        ordering = ['due_at', '-created_at']
        indexes = [
            models.Index(fields=['status', 'assignee_role']),
            models.Index(fields=['status', 'due_at']),
            models.Index(fields=['entity_type', 'entity_id']),
        ]
        verbose_name = 'مهمة'
        verbose_name_plural = 'المهام'

    def __str__(self) -> str:
        return self.title

    @property
    def is_open(self) -> bool:
        return self.status in TaskQuerySet.OPEN_STATUSES

    @property
    def is_overdue(self) -> bool:
        return bool(self.is_open and self.due_at and self.due_at < timezone.now())

    @property
    def status_label(self) -> str:
        return dict(self.STATUS_CHOICES).get(self.status, self.status)

    @property
    def status_tone(self) -> str:
        return {'Open': 'info', 'InProgress': 'warn', 'Done': 'ok', 'Cancelled': 'muted'}.get(self.status, 'muted')

    @property
    def priority_label(self) -> str:
        return dict(self.PRIORITY_CHOICES).get(self.priority, self.priority)

    @property
    def priority_tone(self) -> str:
        return {'Low': 'muted', 'Normal': 'info', 'High': 'danger'}.get(self.priority, 'muted')
