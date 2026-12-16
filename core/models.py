from django.conf import settings
from django.db import models


class BaseModel(models.Model):
    created_at = models.DateTimeField('تاريخ الإنشاء', auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField('تاريخ التحديث', auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        abstract = True


class AuditLog(models.Model):
    """سجل تدقيق شامل لكل عملية مؤثرة: من، ماذا، على أي كيان، ومتى، ومن أي عنوان."""

    SEVERITY_CHOICES = [
        ('info', 'معلومة'),
        ('warning', 'تحذير'),
        ('critical', 'حرج'),
    ]

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+', verbose_name='المنفذ',
    )
    username = models.CharField('اسم المستخدم', max_length=150, blank=True, db_index=True)
    action = models.CharField('الإجراء', max_length=60, db_index=True)
    module = models.CharField('الوحدة', max_length=40, blank=True, db_index=True)
    entity = models.CharField('الكيان', max_length=80, blank=True, db_index=True)
    entity_id = models.CharField('معرّف الكيان', max_length=60, blank=True)
    details = models.CharField('التفاصيل', max_length=2000, blank=True)
    old_values = models.JSONField('القيم السابقة', default=dict, blank=True)
    new_values = models.JSONField('القيم الجديدة', default=dict, blank=True)
    severity = models.CharField('الأهمية', max_length=10, choices=SEVERITY_CHOICES, default='info')
    ip = models.GenericIPAddressField('عنوان IP', null=True, blank=True)
    user_agent = models.CharField('المتصفح', max_length=400, blank=True)
    method = models.CharField('طريقة الطلب', max_length=10, blank=True)
    path = models.CharField('المسار', max_length=500, blank=True)
    status_code = models.PositiveSmallIntegerField('رمز الاستجابة', null=True, blank=True)
    duration_ms = models.PositiveIntegerField('المدة (مللي)', null=True, blank=True)
    request_id = models.CharField('معرّف الطلب', max_length=40, blank=True, db_index=True)
    at = models.DateTimeField('التاريخ', auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-at']
        indexes = [
            models.Index(fields=['action', 'at']),
            models.Index(fields=['entity', 'entity_id']),
            models.Index(fields=['actor', 'at']),
            models.Index(fields=['module', 'at']),
            models.Index(fields=['severity', 'at']),
            models.Index(fields=['username', 'at']),
        ]
        verbose_name = 'سجل تدقيق'
        verbose_name_plural = 'سجل التدقيق'

    def __str__(self) -> str:
        return f'{self.action} · {self.username or "system"} · {self.at:%Y-%m-%d %H:%M}'


class NotificationQuerySet(models.QuerySet):
    def portal(self, user):
        return self.filter(user=user, channel__in=['Portal', 'EmployeeApp'], status='Sent')

    def inbox(self, user):
        return self.portal(user).filter(archived_at__isnull=True)

    def recent(self):
        return self.order_by(models.functions.Coalesce('last_at', 'at').desc(), '-pk')


class Notification(models.Model):
    objects = NotificationQuerySet.as_manager()
    CATEGORY_CHOICES = [
        ('Action', 'يتطلب إجراءً'),
        ('Info', 'للعلم'),
        ('Queue', 'طابور عمل'),
        ('Escalation', 'تصعيد'),
        ('System', 'نظام'),
    ]
    CHANNEL_CHOICES = [
        ('Portal', 'البوابة'),
        ('EmployeeApp', 'تطبيق العاملين'),
        ('Sms', 'رسالة نصية'),
        ('Email', 'بريد إلكتروني'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='notifications', verbose_name='المستلم',
    )
    title = models.CharField('العنوان', max_length=200)
    body = models.CharField('النص', max_length=1000, blank=True)
    url = models.CharField('الرابط', max_length=400, blank=True)
    category = models.CharField('التصنيف', max_length=20, choices=CATEGORY_CHOICES, default='Info', db_index=True)
    channel = models.CharField('القناة', max_length=20, choices=CHANNEL_CHOICES, default='Portal')
    module = models.CharField('الوحدة', max_length=40, blank=True)
    template_code = models.CharField('كود القالب', max_length=60, blank=True)
    action_label = models.CharField('نص الإجراء', max_length=80, blank=True)
    required_action = models.CharField('المطلوب', max_length=300, blank=True)
    recipient_reason = models.CharField('سبب الاستلام', max_length=300, blank=True)
    aggregate_key = models.CharField('مفتاح التجميع', max_length=200, blank=True, db_index=True)
    subject_type = models.CharField('نوع الموضوع', max_length=60, blank=True)
    subject_id = models.CharField('معرّف الموضوع', max_length=60, blank=True)
    actor_username = models.CharField('منفذ الإجراء', max_length=150, blank=True)
    occurrences = models.PositiveIntegerField('عدد التكرارات', default=1)
    last_at = models.DateTimeField('آخر تحديث', null=True, blank=True)
    status = models.CharField(
        'حالة التسليم', max_length=20, default='Sent',
        choices=[('Pending', 'معلّق'), ('Sent', 'مُسلَّم'), ('Failed', 'فاشل')],
    )
    attempts = models.PositiveIntegerField('محاولات التسليم', default=0)
    error = models.CharField('خطأ التسليم', max_length=900, blank=True)
    sent_at = models.DateTimeField('تاريخ التسليم', null=True, blank=True)
    completed_at = models.DateTimeField('تاريخ الانتهاء', null=True, blank=True)
    archived_at = models.DateTimeField('تاريخ الأرشفة', null=True, blank=True)
    read_at = models.DateTimeField('تاريخ القراءة', null=True, blank=True)
    at = models.DateTimeField('التاريخ', auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-at']
        indexes = [
            models.Index(fields=['user', 'read_at', 'at']),
            models.Index(fields=['user', 'category', 'at']),
            models.Index(fields=['aggregate_key']),
            models.Index(fields=['subject_type', 'subject_id']),
            models.Index(fields=['module', 'at']),
        ]
        verbose_name = 'إشعار'
        verbose_name_plural = 'الإشعارات'

    def __str__(self) -> str:
        return self.title

    @property
    def is_unread(self) -> bool:
        return self.read_at is None


class NotificationTemplate(models.Model):
    code = models.CharField('الكود', max_length=60, unique=True)
    name = models.CharField('الاسم', max_length=160)
    channel = models.CharField('القناة', max_length=20, default='Portal')
    subject = models.CharField('الموضوع', max_length=200)
    body = models.TextField('النص')
    variables = models.CharField('المتغيرات', max_length=400, blank=True)
    is_active = models.BooleanField('نشط', default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code']
        verbose_name = 'قالب إشعار'
        verbose_name_plural = 'قوالب الإشعارات'

    def __str__(self) -> str:
        return f'{self.code} — {self.name}'

    def get_channel_display(self):
        return dict(Notification.CHANNEL_CHOICES).get(self.channel, self.channel)


class SystemSetting(models.Model):
    key = models.CharField('المفتاح', max_length=80, unique=True)
    value = models.CharField('القيمة', max_length=2000)
    value_type = models.CharField(
        'النوع', max_length=20, default='string',
        choices=[('string', 'نص'), ('int', 'رقم'), ('bool', 'نعم/لا'), ('json', 'JSON')],
    )
    group = models.CharField('المجموعة', max_length=60, default='General')
    label = models.CharField('الاسم', max_length=160, blank=True)
    description = models.CharField('الوصف', max_length=400, blank=True)
    is_public = models.BooleanField('قابل للعرض', default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['group', 'key']
        indexes = [models.Index(fields=['group', 'key'])]
        verbose_name = 'إعداد نظام'
        verbose_name_plural = 'إعدادات النظام'

    def __str__(self) -> str:
        return self.key

    def as_python(self):
        if self.value_type == 'int':
            try:
                return int(self.value)
            except ValueError:
                return 0
        if self.value_type == 'bool':
            return self.value.strip().lower() in {'1', 'true', 'yes', 'on'}
        if self.value_type == 'json':
            import json
            try:
                return json.loads(self.value)
            except (TypeError, ValueError):
                return None
        return self.value


class ReferenceItem(models.Model):
    """قوائم مرجعية قابلة للإدارة (مصادر الاحتياج، أسباب التبرير، ...)."""

    set = models.CharField('المجموعة', max_length=60, db_index=True)
    code = models.CharField('الكود', max_length=60)
    name = models.CharField('الاسم', max_length=160)
    sort_order = models.PositiveSmallIntegerField('الترتيب', default=0)
    is_active = models.BooleanField('نشط', default=True)

    class Meta:
        ordering = ['set', 'sort_order', 'name']
        constraints = [models.UniqueConstraint(fields=['set', 'code'], name='uq_reference_set_code')]
        indexes = [models.Index(fields=['set', 'is_active', 'sort_order'])]
        verbose_name = 'بند مرجعي'
        verbose_name_plural = 'القوائم المرجعية'

    def __str__(self) -> str:
        return self.name


class PostalRegion(models.Model):
    code = models.CharField('الكود', max_length=20, unique=True)
    name = models.CharField('الاسم', max_length=120)

    class Meta:
        ordering = ['name']
        verbose_name = 'منطقة بريدية'
        verbose_name_plural = 'المناطق البريدية'

    def __str__(self) -> str:
        return self.name


class Governorate(models.Model):
    code = models.CharField('الكود', max_length=20, unique=True)
    name = models.CharField('الاسم', max_length=120)

    class Meta:
        ordering = ['name']
        verbose_name = 'محافظة'
        verbose_name_plural = 'المحافظات'

    def __str__(self) -> str:
        return self.name


class City(models.Model):
    governorate = models.ForeignKey(Governorate, on_delete=models.PROTECT, related_name='cities', verbose_name='المحافظة')
    name = models.CharField('المدينة', max_length=120)
    is_active = models.BooleanField('نشطة', default=True)

    class Meta:
        ordering = ['governorate__name', 'name']
        constraints = [models.UniqueConstraint(fields=['governorate', 'name'], name='uq_city_governorate_name')]
        indexes = [models.Index(fields=['governorate', 'is_active'])]
        verbose_name = 'مدينة'
        verbose_name_plural = 'المدن'

    def __str__(self) -> str:
        return f'{self.name} — {self.governorate.name}'


class Announcement(models.Model):
    code = models.CharField('الكود', max_length=40, unique=True)
    job_title = models.CharField('الوظيفة', max_length=160)
    unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    grade = models.CharField('الدرجة', max_length=80, blank=True)
    description = models.TextField('الوصف', blank=True)
    from_date = models.DateField('من تاريخ', null=True, blank=True)
    to_date = models.DateField('إلى تاريخ', null=True, blank=True)
    status = models.CharField(
        'الحالة', max_length=20, default='open',
        choices=[('open', 'مفتوح'), ('closed', 'مغلق'), ('draft', 'مسودة')],
    )
    is_active = models.BooleanField('نشط', default=True)

    class Meta:
        ordering = ['-to_date', 'job_title']
        indexes = [models.Index(fields=['status', 'to_date'])]
        verbose_name = 'إعلان وظيفي'
        verbose_name_plural = 'الإعلانات الوظيفية'

    def __str__(self) -> str:
        return self.job_title
