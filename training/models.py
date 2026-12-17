"""نماذج موديول التدريب — تمثيل كامل لدورة: البيانات الأساسية ← البرامج ← الاحتياجات
← الخطط ← الأحداث ← المجموعات ← الترشيحات ← الحضور ← النتائج ← التقييم ← الترحيل.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Count, Exists, OuterRef, Q, Sum

from core.models import BaseModel


class Statuses:
    ACTIVE = 'Active'
    INACTIVE = 'Inactive'
    SUSPENDED = 'Suspended'
    STOPPED = 'Stopped'
    AVAILABLE = 'Available'
    MAINTENANCE = 'Maintenance'
    ACCREDITED = 'Accredited'
    DRAFT = 'Draft'
    APPROVED = 'Approved'
    EXPIRED = 'Expired'
    OPEN = 'Open'
    CLOSED = 'Closed'
    NEED_SENT = 'NeedSent'
    NEED_PENDING_REVIEW = 'PendingReview'
    NEED_RETURNED = 'NeedReturned'
    NEED_INQUIRY = 'NeedInquiry'
    NEED_EXCLUDED = 'NeedExcluded'
    NEED_CONVERTED = 'NeedConverted'
    NEED_PLANNED_EXECUTION = 'PlannedExecution'
    NEED_EXECUTED = 'Executed'
    PLANNED = 'Planned'
    IN_PROGRESS = 'InProgress'
    COMPLETED = 'Completed'
    PENDING_APPROVAL = 'PendingApproval'
    OPEN_NOMINATION = 'OpenNomination'
    CLOSED_NOMINATION = 'ClosedNomination'
    PENDING_RESULTS = 'PendingResults'
    CANCELLED = 'Cancelled'
    SUBMITTED = 'Submitted'
    RETURNED = 'Returned'
    REJECTED = 'Rejected'


class NameOf:
    INTERNAL = 'Internal'
    EXTERNAL = 'External'
    BOTH = 'Both'
    IN_PERSON = 'InPerson'
    ONLINE = 'Online'
    HALL = 'Hall'
    SHARED = 'Shared'
    FIXED = 'Fixed'
    MOVABLE = 'Movable'
    PASS_ATTENDANCE = 'Attendance'
    PASS_EXAM = 'Exam'
    PASS_BOTH = 'AttendanceAndExam'
    PASS_PRACTICAL = 'Practical'
    HIGH = 'High'
    MEDIUM = 'Medium'
    LOW = 'Low'
    FROM_PLAN = 'Plan'
    EXCEPTIONAL = 'Exceptional'


def _choices(*pairs):
    return list(pairs)


PRIORITY_CHOICES = _choices(
    (NameOf.HIGH, 'مرتفعة'), (NameOf.MEDIUM, 'متوسطة'), (NameOf.LOW, 'منخفضة'),
)
DELIVERY_TYPE_CHOICES = _choices(
    (NameOf.INTERNAL, 'داخلي'), (NameOf.EXTERNAL, 'خارجي'), (NameOf.BOTH, 'كلاهما'),
)
DELIVERY_MODE_CHOICES = _choices((NameOf.IN_PERSON, 'حضوري'), (NameOf.ONLINE, 'أونلاين'))
PASS_METHOD_CHOICES = _choices(
    (NameOf.PASS_ATTENDANCE, 'الحضور فقط'), (NameOf.PASS_EXAM, 'الاختبار فقط'),
    (NameOf.PASS_BOTH, 'الحضور والاختبار'), (NameOf.PASS_PRACTICAL, 'تقييم عملي'),
)
DELIVERY_STATUS_CHOICES = _choices(
    (Statuses.PLANNED, 'مخططة'), (Statuses.IN_PROGRESS, 'جارٍ التنفيذ'),
    (Statuses.COMPLETED, 'منفذة'), (Statuses.CANCELLED, 'ملغاة'),
)
EVENT_STATUS_CHOICES = _choices(
    (Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
    (Statuses.RETURNED, 'معاد للتعديل'),
    (Statuses.APPROVED, 'معتمد'), (Statuses.OPEN_NOMINATION, 'مفتوح للترشيحات'),
    (Statuses.CLOSED_NOMINATION, 'مغلق للترشيحات'), (Statuses.IN_PROGRESS, 'جارٍ التنفيذ'),
    (Statuses.PENDING_RESULTS, 'قيد اعتماد النتائج'), (Statuses.COMPLETED, 'مكتمل'),
    (Statuses.CLOSED, 'مغلق'), (Statuses.CANCELLED, 'ملغى'),
)
PLAN_STATUS_CHOICES = _choices(
    (Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
    (Statuses.RETURNED, 'معادة للتعديل'),
    (Statuses.APPROVED, 'معتمدة'), (Statuses.IN_PROGRESS, 'جارٍ التنفيذ'),
    (Statuses.CLOSED, 'مغلقة'),
)
PLAN_ITEM_STATUS_CHOICES = _choices(
    (Statuses.PLANNED, 'مخطط'), (Statuses.IN_PROGRESS, 'جارٍ التنفيذ'), (Statuses.COMPLETED, 'منفذ'),
)
NEED_STATUS_CHOICES = _choices(
    (Statuses.DRAFT, 'مسودة'), (Statuses.NEED_SENT, 'بانتظار اعتماد الجهة'),
    (Statuses.NEED_PENDING_REVIEW, 'قيد مراجعة التدريب'),
    (Statuses.APPROVED, 'مراجع ومقبول'), (Statuses.NEED_RETURNED, 'معاد للاستكمال'),
    (Statuses.NEED_INQUIRY, 'استفسار'), (Statuses.NEED_EXCLUDED, 'مستبعد'),
    (Statuses.NEED_CONVERTED, 'مرتبط بخطة'),
    (Statuses.NEED_PLANNED_EXECUTION, 'مخطط للتنفيذ'),
    (Statuses.NEED_EXECUTED, 'تم التنفيذ'),
)
SURVEY_STATUS_CHOICES = _choices(
    (Statuses.DRAFT, 'مسودة'), (Statuses.OPEN, 'مفتوحة'), (Statuses.CLOSED, 'مغلقة'),
)
NOMINATION_STATUS_CHOICES = _choices(
    ('Pending', 'مرشح مبدئي'), ('Confirmed', 'مرشح مؤكد'), ('Waitlist', 'قائمة انتظار'),
    ('Apology', 'معتذر'), ('Substituted', 'مستبدل'), ('Cancelled', 'ملغي'),
)
RESULT_STATUS_CHOICES = _choices(
    ('Passed', 'اجتاز'), ('Failed', 'لم يجتز'), ('Absent', 'تخلف عن الحضور'),
    ('Incomplete', 'لم يستكمل التدريب'),
    ('NoExam', 'لم يؤد الاختبار'), ('PendingReview', 'قيد المراجعة'),
)
ATTENDANCE_STATUS_CHOICES = _choices(
    ('Present', 'حاضر'), ('Absent', 'غائب'), ('Partial', 'جزئي'), ('Apology', 'معتذر'),
)
EVALUATION_TYPES = _choices(
    ('Program', 'تقييم البرنامج'), ('Trainer', 'تقييم المدرب'), ('Provider', 'تقييم جهة التدريب'),
    ('Venue', 'تقييم التجهيزات والموقع'), ('Impact', 'تقييم أثر التدريب'),
)
NEED_SOURCE_CHOICES = _choices(
    ('Plan', 'الخطة التدريبية'), ('JobAnalysis', 'تحليل الوظائف'), ('Performance', 'تقييم الأداء'),
    ('Management', 'طلب إداري'), ('Compliance', 'متطلبات رقابية'), ('Technology', 'تحديث تقني'),
    ('Other', 'أخرى'),
)


class AutoCodeModel(BaseModel):
    """يولّد كودًا readable بعد الحفظ الأول دون تعريض قيد الفرادة للتصادم."""

    code_prefix = 'ROW'
    code = models.CharField('الكود', max_length=30, unique=True, blank=True)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = f'~{uuid4().hex[:16]}'
        super().save(*args, **kwargs)
        if self.code.startswith('~'):
            self.code = f'{self.code_prefix}-{self.pk:05d}'
            super().save(update_fields=['code'])


class TrainingCategory(AutoCodeModel):
    code_prefix = 'CAT'
    name = models.CharField('اسم التصنيف', max_length=160)
    parent = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.PROTECT,
        related_name='children', verbose_name='التصنيف الرئيسي',
    )
    description = models.CharField('الوصف', max_length=400, blank=True)
    is_active = models.BooleanField('نشط', default=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['parent', 'name'], name='uq_category_parent_name')]
        indexes = [models.Index(fields=['parent', 'is_active'])]
        verbose_name = 'تصنيف تدريبي'
        verbose_name_plural = 'تصنيفات التدريب'

    def __str__(self) -> str:
        return self.name


class JobTitle(models.Model):
    name = models.CharField('المسمى الوظيفي', max_length=160, unique=True)
    sap_code = models.CharField('كود SAP', max_length=30, blank=True)
    is_active = models.BooleanField('نشط', default=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'مسمى وظيفي'
        verbose_name_plural = 'المسميات الوظيفية'

    def __str__(self) -> str:
        return self.name


class TrainingCenter(AutoCodeModel):
    code_prefix = 'CTR'
    name = models.CharField('اسم المركز', max_length=160)
    governorate = models.ForeignKey(
        'core.Governorate', null=True, blank=True, on_delete=models.PROTECT,
        related_name='centers', verbose_name='المحافظة',
    )
    city = models.ForeignKey(
        'core.City', null=True, blank=True, on_delete=models.PROTECT,
        related_name='centers', verbose_name='المدينة',
    )
    address = models.CharField('العنوان التفصيلي', max_length=300, blank=True)
    location_url = models.URLField('الموقع الجغرافي', max_length=500, blank=True)
    manager_file_number = models.CharField('رقم ملف مسئول المركز', max_length=30, blank=True)
    manager_name = models.CharField('مسئول المركز', max_length=160, blank=True)
    alternate_manager_file_number = models.CharField('رقم ملف المسئول البديل', max_length=30, blank=True)
    alternate_manager_name = models.CharField('المسئول البديل', max_length=160, blank=True)
    phone = models.CharField('الهاتف', max_length=30, blank=True)
    email = models.EmailField('البريد الإلكتروني', blank=True)
    working_days = models.CharField('أيام العمل', max_length=120, blank=True)
    working_hours = models.CharField('ساعات العمل', max_length=120, blank=True)
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.ACTIVE,
        choices=[(Statuses.ACTIVE, 'نشط'), (Statuses.SUSPENDED, 'متوقف')],
    )

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['status', 'name']),
            models.Index(fields=['governorate', 'city']),
        ]
        verbose_name = 'مركز تدريب'
        verbose_name_plural = 'مراكز التدريب'

    def __str__(self) -> str:
        return self.name

    @property
    def usable_equipment(self):
        return self.equipment.filter(status=Statuses.AVAILABLE)


class Hall(AutoCodeModel):
    code_prefix = 'HALL'
    center = models.ForeignKey(TrainingCenter, on_delete=models.PROTECT, related_name='halls', verbose_name='المركز')
    name = models.CharField('اسم/رقم القاعة', max_length=120)
    location_inside = models.CharField('الموقع داخل المركز', max_length=160, blank=True)
    hall_type = models.CharField(
        'نوع القاعة', max_length=30, default='Lecture',
        choices=[('Lecture', 'قاعة محاضرات'), ('Lab', 'معمل حاسب آلي'), ('Workshop', 'ورشة عمل'),
                 ('MultiPurpose', 'متعددة الأغراض'), ('Other', 'أخرى')],
    )
    capacity = models.PositiveIntegerField('السعة', default=1, validators=[MinValueValidator(1)])
    accessible_for_disabled = models.BooleanField('ملائمة لذوي الإعاقة', default=False)
    description = models.CharField('الوصف', max_length=400, blank=True)
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.AVAILABLE,
        choices=[(Statuses.AVAILABLE, 'متاحة'), (Statuses.MAINTENANCE, 'صيانة'), (Statuses.STOPPED, 'متوقفة')],
    )

    class Meta:
        ordering = ['center__name', 'name']
        constraints = [models.UniqueConstraint(fields=['center', 'name'], name='uq_hall_center_name')]
        indexes = [models.Index(fields=['center', 'status'])]
        verbose_name = 'قاعة تدريبية'
        verbose_name_plural = 'القاعات التدريبية'

    def __str__(self) -> str:
        return f'{self.center.name} — {self.name}'


class EquipmentType(AutoCodeModel):
    code_prefix = 'EQT'
    name = models.CharField('اسم التجهيز', max_length=120)
    unit = models.CharField(
        'وحدة القياس', max_length=20, default='Device',
        choices=[('Device', 'جهاز'), ('Unit', 'وحدة'), ('Set', 'طقم'),
                 ('Piece', 'قطعة'), ('Screen', 'شاشة')],
    )
    is_active = models.BooleanField('نشط', default=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'نوع تجهيز'
        verbose_name_plural = 'أنواع التجهيزات'

    def __str__(self) -> str:
        return self.name


class CenterEquipment(BaseModel):
    center = models.ForeignKey(TrainingCenter, on_delete=models.PROTECT, related_name='equipment', verbose_name='المركز')
    equipment_type = models.ForeignKey(EquipmentType, on_delete=models.PROTECT, related_name='center_items', verbose_name='نوع التجهيز')
    placement_type = models.CharField(
        'مكان التجهيز', max_length=20, default=NameOf.HALL,
        choices=[(NameOf.HALL, 'داخل قاعة محددة'), (NameOf.SHARED, 'مشترك بالمركز')],
    )
    hall = models.ForeignKey(Hall, null=True, blank=True, on_delete=models.PROTECT, related_name='equipment', verbose_name='القاعة')
    total_qty = models.PositiveIntegerField('الكمية الإجمالية', default=0)
    usable_qty = models.PositiveIntegerField('الكمية الصالحة', default=0)
    mobility_type = models.CharField(
        'الإتاحة', max_length=20, default=NameOf.MOVABLE,
        choices=[(NameOf.FIXED, 'ثابت'), (NameOf.MOVABLE, 'متنقل')],
    )
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.AVAILABLE,
        choices=[(Statuses.AVAILABLE, 'متاح'), (Statuses.MAINTENANCE, 'صيانة'), (Statuses.STOPPED, 'متوقف')],
    )

    class Meta:
        ordering = ['center__name', 'equipment_type__name']
        constraints = [
            models.CheckConstraint(condition=models.Q(usable_qty__lte=models.F('total_qty')), name='ck_equipment_usable_lte_total'),
        ]
        indexes = [
            models.Index(fields=['center', 'equipment_type']),
            models.Index(fields=['hall', 'status']),
        ]
        verbose_name = 'تجهيز مركز'
        verbose_name_plural = 'تجهيزات المراكز'

    def __str__(self) -> str:
        return f'{self.center.name} — {self.equipment_type.name}'


class CenterEquipmentNeed(BaseModel):
    """احتياج مركز من التجهيزات: يُسجَّل الطلب وتُخصم منه الكميات الموفَّرة تباعًا،
    وتتحول كل كمية موفَّرة إلى رصيد فعلي في CenterEquipment (جزئيًا أو كليًا)."""

    STATUS_PENDING = 'Pending'
    STATUS_PARTIAL = 'Partial'
    STATUS_FULFILLED = 'Fulfilled'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'قيد التوفير'),
        (STATUS_PARTIAL, 'مكتمل جزئيًا'),
        (STATUS_FULFILLED, 'مكتمل'),
    ]

    center = models.ForeignKey(TrainingCenter, on_delete=models.CASCADE,
                               related_name='equipment_needs', verbose_name='المركز')
    equipment_type = models.ForeignKey(EquipmentType, on_delete=models.PROTECT,
                                       related_name='needs', verbose_name='نوع التجهيز')
    hall = models.ForeignKey(Hall, null=True, blank=True, on_delete=models.PROTECT,
                             related_name='equipment_needs', verbose_name='القاعة')
    requested_qty = models.PositiveIntegerField('الكمية المطلوبة')
    fulfilled_qty = models.PositiveIntegerField('الكمية الموفَّرة', default=0)
    status = models.CharField('الحالة', max_length=20, default=STATUS_PENDING,
                              choices=STATUS_CHOICES)
    notes = models.CharField('ملاحظات', max_length=300, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(fulfilled_qty__lte=models.F('requested_qty')),
                name='ck_need_fulfilled_lte_requested'),
        ]
        indexes = [models.Index(fields=['center', 'status'])]
        verbose_name = 'احتياج تجهيز'
        verbose_name_plural = 'احتياجات التجهيزات'

    @property
    def remaining_qty(self) -> int:
        return max(self.requested_qty - self.fulfilled_qty, 0)

    def __str__(self) -> str:
        return f'{self.center.name} — {self.equipment_type.name} ({self.remaining_qty})'


class Trainer(BaseModel):
    trainer_type = models.CharField('نوع المدرب', max_length=20, default='Internal',
                                   choices=[('Internal', 'داخلي'), ('External', 'خارجي')])
    file_number = models.CharField('رقم الملف', max_length=30, unique=True)
    full_name = models.CharField('الاسم', max_length=160)
    job_title = models.CharField('الوظيفة', max_length=160, blank=True)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True)
    org_unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    phone = models.CharField('الهاتف', max_length=30, blank=True)
    email = models.EmailField('البريد الإلكتروني', blank=True)
    years_experience = models.PositiveSmallIntegerField('سنوات الخبرة', null=True, blank=True)
    qualifications = models.TextField('المؤهلات والشهادات', blank=True)
    accreditation_date = models.DateField('تاريخ الاعتماد', default=date.today)
    accreditation_expiry = models.DateField('صلاحية الاعتماد', null=True, blank=True)
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.ACCREDITED,
        choices=[(Statuses.ACCREDITED, 'معتمد'), (Statuses.SUSPENDED, 'موقوف'), (Statuses.INACTIVE, 'غير نشط')],
    )
    sap_synced_at = models.DateTimeField('آخر مزامنة مع SAP', null=True, blank=True)
    programs = models.ManyToManyField('TrainingProgram', blank=True, related_name='trainers', verbose_name='البرامج المؤهل لها')

    class Meta:
        ordering = ['full_name']
        indexes = [
            models.Index(fields=['status', 'full_name']),
            models.Index(fields=['org_unit_code']),
        ]
        verbose_name = 'مدرب'
        verbose_name_plural = 'المدربون'

    def __str__(self) -> str:
        return f'{self.full_name} ({self.file_number})'


class Coordinator(BaseModel):
    file_number = models.CharField('رقم الملف', max_length=30, unique=True)
    full_name = models.CharField('الاسم', max_length=160)
    job_title = models.CharField('الوظيفة', max_length=160, blank=True)
    coordination_type = models.CharField(
        'نوع التنسيق', max_length=20, default=NameOf.INTERNAL,
        choices=[(NameOf.INTERNAL, 'داخلي'), (NameOf.EXTERNAL, 'خارجي'), (NameOf.BOTH, 'كلاهما')],
    )
    start_date = models.DateField('بداية التكليف', null=True, blank=True)
    end_date = models.DateField('نهاية التكليف', null=True, blank=True)
    is_active = models.BooleanField('نشط', default=True)
    sap_synced_at = models.DateTimeField('آخر مزامنة مع SAP', null=True, blank=True)
    centers = models.ManyToManyField(TrainingCenter, blank=True, related_name='coordinators', verbose_name='مراكز التدريب')

    class Meta:
        ordering = ['full_name']
        indexes = [models.Index(fields=['is_active', 'coordination_type'])]
        verbose_name = 'منسق تدريب'
        verbose_name_plural = 'منسقو التدريب'

    def __str__(self) -> str:
        return f'{self.full_name} ({self.file_number})'


class ExternalEntityType(AutoCodeModel):
    code_prefix = 'EXPT'
    name = models.CharField('اسم النوع', max_length=120)
    is_active = models.BooleanField('نشط', default=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'نوع جهة خارجية'
        verbose_name_plural = 'أنواع جهات التدريب الخارجية'

    def __str__(self) -> str:
        return self.name


class ExternalEntity(AutoCodeModel):
    code_prefix = 'EXT'
    name = models.CharField('اسم الجهة', max_length=200)
    entity_type = models.ForeignKey(
        ExternalEntityType, on_delete=models.PROTECT, related_name='entities',
        verbose_name='نوع الجهة', null=True, blank=True,
    )
    address = models.CharField('العنوان', max_length=300, blank=True)
    contact_person = models.CharField('مسئول التواصل', max_length=160, blank=True)
    phone = models.CharField('الهاتف', max_length=30, blank=True)
    email = models.EmailField('البريد الإلكتروني', blank=True)
    accreditation_info = models.TextField('بيانات الاعتماد', blank=True)
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.ACCREDITED,
        choices=[(Statuses.ACCREDITED, 'معتمدة'), (Statuses.SUSPENDED, 'موقوفة'), (Statuses.INACTIVE, 'غير نشطة')],
    )

    class Meta:
        ordering = ['name']
        verbose_name = 'جهة تدريب خارجية'
        verbose_name_plural = 'جهات التدريب الخارجية'

    def __str__(self) -> str:
        return self.name


class Contract(BaseModel):
    external_entity = models.ForeignKey(ExternalEntity, on_delete=models.PROTECT, related_name='contracts', verbose_name='الجهة')
    serial_no = models.CharField('الرقم المسلسل', max_length=60, blank=True)
    contract_no = models.CharField('رقم العقد', max_length=60)
    assignment_date = models.DateField('تاريخ الإسناد', null=True, blank=True)
    start_date = models.DateField('تاريخ البداية', null=True, blank=True)
    end_date = models.DateField('تاريخ النهاية', null=True, blank=True)
    value = models.DecimalField('القيمة', max_digits=18, decimal_places=2, null=True, blank=True)
    ceiling = models.DecimalField('سقف التعاقد', max_digits=18, decimal_places=2, null=True, blank=True)
    covered_programs = models.CharField('البرامج المشمولة', max_length=400, blank=True)
    capacity = models.PositiveIntegerField('الطاقة الاستيعابية', null=True, blank=True)
    attachment = models.FileField('نسخة العقد', upload_to='contracts/%Y/%m/', blank=True,
                                  validators=[FileExtensionValidator(['pdf', 'doc', 'docx'])])
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.ACTIVE,
        choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.ACTIVE, 'ساري'), (Statuses.EXPIRED, 'منتهي'),
                 (Statuses.SUSPENDED, 'موقوف'), (Statuses.CANCELLED, 'ملغى')],
    )
    programs = models.ManyToManyField('TrainingProgram', through='ContractProgram', blank=True,
                                      related_name='contracts', verbose_name='البرامج')

    class Meta:
        ordering = ['-start_date', 'contract_no']
        constraints = [models.UniqueConstraint(fields=['external_entity', 'contract_no'], name='uq_contract_entity_no')]
        indexes = [
            models.Index(fields=['external_entity', 'status']),
            models.Index(fields=['start_date', 'end_date']),
        ]
        verbose_name = 'عقد'
        verbose_name_plural = 'العقود'

    def __str__(self) -> str:
        return f'{self.contract_no} — {self.external_entity.name}'


class ContractProgram(BaseModel):
    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='contract_programs')
    program = models.ForeignKey('TrainingProgram', on_delete=models.PROTECT, related_name='contract_links')
    contracted_count = models.PositiveIntegerField('العدد المتعاقد عليه', default=0)
    groups_count = models.PositiveIntegerField('عدد المجموعات', default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['contract', 'program'], name='uq_contract_program')]
        verbose_name = 'برنامج داخل عقد'
        verbose_name_plural = 'برامج العقود'


class ScientificMaterial(AutoCodeModel):
    code_prefix = 'MAT'
    name = models.CharField('اسم المادة', max_length=200)
    category = models.ForeignKey(TrainingCategory, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='materials', verbose_name='التصنيف')
    description = models.TextField('الوصف', blank=True)
    content_owner_file_number = models.CharField('مراجع المحتوى', max_length=30, blank=True)
    content_owner_name = models.CharField('اسم المراجع', max_length=160, blank=True)
    content_owners = models.ManyToManyField(
        'accounts.Employee', blank=True, related_name='content_materials',
        verbose_name='مالكو المحتوى',
    )
    is_active = models.BooleanField('نشطة', default=True)
    programs = models.ManyToManyField('TrainingProgram', blank=True, related_name='materials', verbose_name='البرامج')

    class Meta:
        ordering = ['name']
        indexes = [models.Index(fields=['category', 'is_active'])]
        verbose_name = 'مادة علمية'
        verbose_name_plural = 'المواد العلمية'

    @property
    def current_version(self):
        """أحدث إصدار للمادة — نفس ترتيب صفحة التفاصيل (تاريخ الإصدار ثم الأحدث)."""
        return max(self.versions.all(),
                   key=lambda v: (v.issue_date or date.min, v.pk), default=None)

    def __str__(self) -> str:
        return self.name


class MaterialVersion(BaseModel):
    material = models.ForeignKey(ScientificMaterial, on_delete=models.PROTECT, related_name='versions', verbose_name='المادة')
    version_no = models.CharField('رقم الإصدار', max_length=30)
    issue_date = models.DateField('تاريخ الإصدار', default=date.today)
    file = models.FileField('الملف', upload_to='materials/%Y/%m/', blank=True,
                            validators=[FileExtensionValidator(['pdf', 'doc', 'docx', 'ppt', 'pptx', 'xls', 'xlsx'])])
    update_description = models.TextField('وصف التحديث', blank=True)
    status = models.CharField(
        'حالة الإصدار', max_length=20, default=Statuses.DRAFT,
        choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.APPROVED, 'معتمد')],
    )
    approved_by = models.CharField('المعتمد', max_length=160, blank=True)
    approved_date = models.DateField('تاريخ الاعتماد', null=True, blank=True)

    class Meta:
        ordering = ['material__name', '-issue_date']
        constraints = [models.UniqueConstraint(fields=['material', 'version_no'], name='uq_material_version')]
        indexes = [models.Index(fields=['material', 'status'])]
        verbose_name = 'إصدار مادة'
        verbose_name_plural = 'إصدارات المواد'

    def __str__(self) -> str:
        return f'{self.material.name} — إصدار {self.version_no}'


class TrainingProgram(AutoCodeModel):
    code_prefix = 'PRG'
    name = models.CharField('اسم البرنامج', max_length=200)
    category = models.ForeignKey(TrainingCategory, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='programs', verbose_name='التصنيف')
    description = models.TextField('وصف البرنامج', blank=True)
    objectives = models.TextField('الأهداف التدريبية', blank=True)
    allowed_delivery_type = models.CharField('نوع التنفيذ المسموح', max_length=20, default=NameOf.BOTH,
                                             choices=DELIVERY_TYPE_CHOICES)
    suggested_days = models.PositiveSmallIntegerField('عدد الأيام المقترح', default=1)
    suggested_hours = models.PositiveSmallIntegerField('عدد الساعات المقترح', default=5)
    recommended_capacity = models.PositiveIntegerField('السعة الموصى بها', null=True, blank=True)
    pass_method = models.CharField('طريقة الاجتياز', max_length=30, default=NameOf.PASS_ATTENDANCE,
                                   choices=PASS_METHOD_CHOICES)
    min_attendance_percent = models.PositiveSmallIntegerField(
        'الحد الأدنى للحضور %', null=True, blank=True, validators=[MaxValueValidator(100)],
    )
    pass_score = models.DecimalField('درجة النجاح', max_digits=6, decimal_places=2, null=True, blank=True)
    version_no = models.PositiveIntegerField('الإصدار', default=1)
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.DRAFT,
        choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.APPROVED, 'معتمد'), (Statuses.INACTIVE, 'غير نشط')],
    )
    target_jobs = models.ManyToManyField(JobTitle, blank=True, related_name='programs', verbose_name='الوظائف المستهدفة')
    material_versions = models.ManyToManyField(MaterialVersion, blank=True, related_name='program_links', verbose_name='المواد العلمية')
    prerequisites = models.ManyToManyField('self', blank=True, symmetrical=False, related_name='required_by',
                                           verbose_name='البرامج السابقة المطلوبة')

    class Meta:
        ordering = ['name']
        indexes = [models.Index(fields=['category', 'status']), models.Index(fields=['status', 'name'])]
        verbose_name = 'برنامج تدريبي'
        verbose_name_plural = 'البرامج التدريبية'

    @property
    def attendance_threshold(self):
        return 80 if self.min_attendance_percent is None else self.min_attendance_percent

    @property
    def pass_rule(self):
        criteria = [self.get_pass_method_display()]
        if self.pass_method in {NameOf.PASS_ATTENDANCE, NameOf.PASS_BOTH}:
            criteria.append(f'الحضور من {self.attendance_threshold}%')
        if self.pass_method != NameOf.PASS_ATTENDANCE:
            criteria.append(f'النجاح من {self.pass_score:g}%' if self.pass_score is not None
                            else 'درجة النجاح غير محددة')
        return ' · '.join(criteria)

    def __str__(self) -> str:
        return self.name


class TrainingProgramVersion(BaseModel):
    program = models.ForeignKey(TrainingProgram, on_delete=models.CASCADE, related_name='versions', verbose_name='البرنامج')
    version_no = models.PositiveIntegerField('رقم الإصدار')
    issue_date = models.DateField('تاريخ الإصدار', default=date.today)
    change_reason = models.CharField('سبب التغيير', max_length=300, blank=True)
    status = models.CharField(
        'الحالة', max_length=20, default=Statuses.APPROVED,
        choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.APPROVED, 'معتمد')],
    )
    name = models.CharField('اسم البرنامج', max_length=200)
    description = models.TextField('وصف البرنامج', blank=True)
    objectives = models.TextField('الأهداف التدريبية', blank=True)
    allowed_delivery_type = models.CharField('نوع التنفيذ المسموح', max_length=20, blank=True)
    suggested_days = models.PositiveSmallIntegerField('عدد الأيام المقترح', default=1)
    suggested_hours = models.PositiveSmallIntegerField('عدد الساعات المقترح', default=5)
    recommended_capacity = models.PositiveIntegerField('السعة الموصى بها', null=True, blank=True)
    pass_method = models.CharField('طريقة الاجتياز', max_length=30, blank=True)
    min_attendance_percent = models.PositiveSmallIntegerField('الحد الأدنى للحضور %', null=True, blank=True)
    pass_score = models.DecimalField('درجة النجاح', max_digits=6, decimal_places=2, null=True, blank=True)
    material_versions = models.ManyToManyField(
        MaterialVersion, blank=True, related_name='program_version_links',
        verbose_name='المواد العلمية')
    created_by_name = models.CharField('منشئ الإصدار', max_length=160, blank=True)

    class Meta:
        ordering = ['-version_no']
        constraints = [models.UniqueConstraint(fields=['program', 'version_no'], name='uq_program_version')]
        indexes = [models.Index(fields=['program', 'status'])]
        verbose_name = 'إصدار برنامج'
        verbose_name_plural = 'إصدارات البرامج'

    def __str__(self) -> str:
        return f'{self.name} — إصدار {self.version_no}'


class NeedsSurveyCycle(AutoCodeModel):
    code_prefix = 'NSC'
    name = models.CharField('اسم العملية', max_length=160)
    target_year = models.PositiveSmallIntegerField('السنة المستهدفة', default=date.today().year)
    start_date = models.DateField('بداية الحصر', default=date.today)
    end_date = models.DateField('نهاية الحصر', default=date.today)
    instructions = models.TextField('تعليمات الحصر', blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.DRAFT, choices=SURVEY_STATUS_CHOICES)

    class Meta:
        ordering = ['-target_year', '-start_date']
        indexes = [models.Index(fields=['status', 'target_year'])]
        verbose_name = 'عملية حصر احتياجات'
        verbose_name_plural = 'عمليات حصر الاحتياجات'

    def __str__(self) -> str:
        return f'{self.name} ({self.target_year})'


class NeedsSurveyRequest(AutoCodeModel):
    """طلب حصر داخل عملية الحصر: يجمع وحدات ويحدد وحدة معتمِدة يعتمد الطلب كاملًا."""

    code_prefix = 'REQ'

    REQUEST_STATUS_CHOICES = _choices(
        ('Pending', 'مسودة الطلب'), ('Submitted', 'لدى الجهة للاعتماد'),
        ('Approved', 'معتمد من الجهة'), ('Returned', 'معاد للاستكمال'),
    )
    cycle = models.ForeignKey(NeedsSurveyCycle, on_delete=models.CASCADE, related_name='requests', verbose_name='العملية')
    title = models.CharField('عنوان الطلب', max_length=160, blank=True)
    approver_org_unit_code = models.CharField('كود الوحدة المعتمدة', max_length=30, blank=True)
    approver_org_unit_name = models.CharField('الوحدة المعتمدة', max_length=160, blank=True)
    approver_manager_file_number = models.CharField('رقم ملف مدير الجهة المعتمدة', max_length=30, blank=True)
    approver_manager_name = models.CharField('مدير الجهة المعتمدة', max_length=160, blank=True)
    status = models.CharField('الحالة', max_length=20, default='Pending', choices=REQUEST_STATUS_CHOICES)
    submitted_by = models.CharField('أُرسل بواسطة', max_length=150, blank=True)
    submitted_at = models.DateTimeField('تاريخ الإرسال', null=True, blank=True)
    reviewed_by = models.CharField('اعتمده', max_length=150, blank=True)
    reviewed_at = models.DateTimeField('تاريخ الاعتماد', null=True, blank=True)
    review_note = models.CharField('ملاحظة الاعتماد', max_length=1000, blank=True)

    class Meta:
        ordering = ['cycle', 'pk']
        indexes = [models.Index(fields=['status', 'cycle'])]
        verbose_name = 'طلب حصر احتياجات'
        verbose_name_plural = 'طلبات الحصر'

    def __str__(self) -> str:
        return self.title or f'طلب حصر #{self.pk}'


class NeedsSurveyUnit(models.Model):
    cycle = models.ForeignKey(NeedsSurveyCycle, on_delete=models.CASCADE, related_name='units', verbose_name='العملية')
    request = models.ForeignKey(NeedsSurveyRequest, on_delete=models.CASCADE,
                                related_name='units', verbose_name='طلب الحصر')
    org_unit_code = models.CharField('كود الوحدة', max_length=30)
    org_unit_name = models.CharField('الوحدة', max_length=160)
    include_sub_units = models.BooleanField('تشمل الوحدات التابعة', default=True)
    manager_file_number = models.CharField('رقم ملف المدير', max_length=30, blank=True)
    manager_name = models.CharField('المدير', max_length=160, blank=True)
    assignee_username = models.CharField('المسؤول عن الإدخال', max_length=150, blank=True)
    no_needs = models.BooleanField('لا توجد احتياجات', default=False)
    started_at = models.DateTimeField('بدء الإدخال', null=True, blank=True)

    class Meta:
        ordering = ['cycle', 'org_unit_name']
        constraints = [models.UniqueConstraint(fields=['cycle', 'org_unit_code'], name='uq_survey_cycle_unit')]
        indexes = [models.Index(fields=['assignee_username'])]
        verbose_name = 'وحدة داخل حصر'
        verbose_name_plural = 'وحدات الحصر'

    def __str__(self) -> str:
        return f'{self.cycle.name} — {self.org_unit_name}'


class NeedsSurveyDelegation(models.Model):
    survey_unit = models.ForeignKey(NeedsSurveyUnit, on_delete=models.CASCADE, related_name='delegations')
    username = models.CharField('اسم المستخدم', max_length=150)
    full_name = models.CharField('الاسم', max_length=160, blank=True)
    created_by = models.CharField('أُنشئ بواسطة', max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['survey_unit', 'username'], name='uq_survey_unit_user')]
        verbose_name = 'تفويض إدخال احتياج'
        verbose_name_plural = 'تفويضات إدخال الاحتياجات'


class TrainingNeed(AutoCodeModel):
    code_prefix = 'NEED'
    cycle = models.ForeignKey(NeedsSurveyCycle, on_delete=models.PROTECT, related_name='needs', verbose_name='العملية')
    org_unit_code = models.CharField('كود الوحدة', max_length=30)
    org_unit_name = models.CharField('الوحدة', max_length=160)
    title = models.CharField('عنوان الاحتياج', max_length=200)
    skill_description = models.TextField('وصف المهارة المطلوبة', blank=True)
    source = models.CharField('مصدر الاحتياج', max_length=30, default='Management', choices=NEED_SOURCE_CHOICES)
    category = models.ForeignKey(TrainingCategory, null=True, blank=True, on_delete=models.PROTECT, related_name='needs')
    proposed_program = models.ForeignKey(TrainingProgram, null=True, blank=True, on_delete=models.PROTECT, related_name='needs')
    priority = models.CharField('الأولوية', max_length=20, default=NameOf.MEDIUM, choices=PRIORITY_CHOICES)
    target_count = models.PositiveIntegerField('العدد المستهدف', default=1)
    planned_count = models.PositiveIntegerField('العدد المخطط', null=True, blank=True)
    approved_count = models.PositiveIntegerField('العدد المعتمد', null=True, blank=True)
    final_priority = models.CharField('الأولوية النهائية', max_length=20, blank=True, choices=PRIORITY_CHOICES)
    timing_from = models.DateField('التوقيت من', null=True, blank=True)
    timing_to = models.DateField('التوقيت إلى', null=True, blank=True)
    required_outcome = models.TextField('النتيجة المطلوبة', blank=True)
    notes = models.TextField('ملاحظات', blank=True)
    attachment = models.FileField('مرفق', upload_to='needs/%Y/%m/', blank=True)
    draft_owner_username = models.CharField('مسودة بواسطة', max_length=150, blank=True)

    @property
    def allocation_cap(self):
        if self.approved_count is not None:
            return self.approved_count
        if self.planned_count is not None:
            return self.planned_count
        return self.target_count

    @property
    def source_label(self):
        from core.models import ReferenceItem
        item = ReferenceItem.objects.filter(set='NeedSource', code=self.source, is_active=True).first()
        return item.name if item else dict(NEED_SOURCE_CHOICES).get(self.source, self.source)

    submitted_by = models.CharField('أُرسل بواسطة', max_length=150, blank=True)
    submitted_at = models.DateTimeField('تاريخ الإرسال', null=True, blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.DRAFT, choices=NEED_STATUS_CHOICES)
    review_reason = models.CharField('ملاحظة المراجعة', max_length=1000, blank=True)
    reviewed_by = models.CharField('المراجع', max_length=150, blank=True)
    reviewed_at = models.DateTimeField('تاريخ المراجعة', null=True, blank=True)
    review_order = models.PositiveIntegerField('ترتيب المراجعة', default=0, db_index=True)
    review_snapshot = models.JSONField('لقطة ما قبل المراجعة', default=dict, blank=True)
    job_titles = models.ManyToManyField(JobTitle, blank=True, related_name='needs', verbose_name='الوظائف المستهدفة')
    employees = models.ManyToManyField('accounts.Employee', blank=True, related_name='needs', verbose_name='الموظفون المستهدفون')

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['cycle', 'org_unit_code', 'status']),
            models.Index(fields=['status', 'priority']),
            models.Index(fields=['proposed_program']),
            models.Index(fields=['org_unit_code', 'status']),
            models.Index(fields=['cycle', 'status', 'priority']),
        ]
        verbose_name = 'احتياج تدريبي'
        verbose_name_plural = 'الاحتياجات التدريبية'

    def __str__(self) -> str:
        return self.title

    @classmethod
    def sync_execution_statuses(cls, need_ids):
        """تتبع حصة كل وحدة عبر البنود دون إسناد تنفيذ وحدة إلى أخرى."""
        needs = cls.objects.filter(pk__in=set(need_ids), status__in=[
            Statuses.APPROVED, Statuses.NEED_CONVERTED, Statuses.NEED_PLANNED_EXECUTION,
            Statuses.NEED_EXECUTED,
        ]).prefetch_related('plan_links')
        needs = list(needs)
        item_ids = {link.plan_item_id for need in needs for link in need.plan_links.all()}
        quotas = {}
        units = {}
        for item_id, code, count in PlanItemNeed.objects.filter(plan_item_id__in=item_ids).values_list(
                'plan_item_id', 'need__org_unit_code', 'allocated_count'):
            units.setdefault(item_id, set()).add(code)
            quotas[item_id, code] = quotas.get((item_id, code), 0) + (count or 0)

        groups = EventGroup.objects.filter(event__plan_item_id__in=item_ids).exclude(
            status=Statuses.CANCELLED).exclude(event__status=Statuses.CANCELLED)
        scheduled = set()
        completed = {}
        for item_id, code, count, capacity, status in groups.values_list(
                'event__plan_item_id', 'unit_allocations__target_unit__org_unit_code',
                'unit_allocations__allocated_count', 'capacity', 'status'):
            # المجموعات القديمة بلا توزيع تخص وحدة محددة فقط إذا كانت الوحيدة بالبند.
            if code is None and len(units[item_id]) == 1:
                code, count = next(iter(units[item_id])), capacity
            if not count:
                continue
            key = (item_id, code)
            scheduled.add(key)
            if status == Statuses.COMPLETED:
                completed[key] = completed.get(key, 0) + count

        changed = []
        for need in needs:
            links = list(need.plan_links.all())
            keys = {(link.plan_item_id, need.org_unit_code) for link in links}
            if not links:
                status = Statuses.APPROVED
            elif not keys.intersection(scheduled):
                status = Statuses.NEED_CONVERTED
            elif (sum(link.allocated_count or 0 for link in links) >= need.allocation_cap
                  and all(completed.get(key, 0) >= quotas[key] for key in keys)):
                status = Statuses.NEED_EXECUTED
            else:
                status = Statuses.NEED_PLANNED_EXECUTION
            if need.status != status:
                need.status = status
                changed.append(need)
        if changed:
            cls.objects.bulk_update(changed, ['status'])
        return {need.pk: need.status for need in changed}

    def sync_execution_status(self):
        updated = self.sync_execution_statuses([self.pk])
        if self.pk not in updated:
            return False
        self.status = updated[self.pk]
        return True


class TrainingPlan(AutoCodeModel):
    code_prefix = 'PLN'
    name = models.CharField('اسم الخطة', max_length=200)
    year = models.PositiveSmallIntegerField('السنة التدريبية', default=date.today().year)
    start_date = models.DateField('تاريخ البداية', default=date.today)
    end_date = models.DateField('تاريخ النهاية', default=date.today)
    estimated_budget = models.DecimalField('الميزانية التقديرية', max_digits=18, decimal_places=2, null=True, blank=True)
    objectives_notes = models.TextField('الأهداف والملاحظات', blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.DRAFT, choices=PLAN_STATUS_CHOICES)
    return_reason = models.CharField('سبب الإرجاع', max_length=500, blank=True)
    version_no = models.PositiveIntegerField('الإصدار', default=1)

    class Meta:
        ordering = ['-year', 'name']
        indexes = [models.Index(fields=['year', 'status'])]
        verbose_name = 'خطة تدريبية'
        verbose_name_plural = 'الخطط التدريبية'

    def __str__(self) -> str:
        return f'{self.name} ({self.year})'

    @property
    def total_target(self):
        # إذا كانت البنود محمّلة بالفعل (prefetch) نتجنب query إضافية
        items = self.items.all()
        return sum(item.target_count for item in items)

    @property
    def total_completed(self):
        return sum(item.completed_count for item in self.items.all())

    @property
    def total_passed(self):
        return sum(item.passed_count for item in self.items.all())

    @property
    def total_estimated(self):
        return sum((item.estimated_cost or 0) for item in self.items.all())

    @property
    def total_actual(self):
        return sum(item.actual_cost for item in self.items.all())

    def totals_from_items(self, items):
        """يحسب إجماليات الخطة من قائمة بنود جاهزة — يتجنب N+1 عند التكرار على خطط متعددة."""
        return {
            'target': sum(item.target_count for item in items),
            'completed': sum(item.completed_count for item in items),
            'passed': sum(item.passed_count for item in items),
            'estimated': sum((item.estimated_cost or 0) for item in items),
            'actual': sum(item.actual_cost for item in items),
        }


class TrainingPlanItem(BaseModel):
    plan = models.ForeignKey(TrainingPlan, on_delete=models.CASCADE, related_name='items', verbose_name='الخطة')
    program = models.ForeignKey(TrainingProgram, null=True, blank=True, on_delete=models.PROTECT, related_name='plan_items')
    title = models.CharField('عنوان البند', max_length=200)
    period_from = models.DateField('الفترة من', null=True, blank=True)
    period_to = models.DateField('الفترة إلى', null=True, blank=True)
    estimated_cost = models.DecimalField('التكلفة التقديرية', max_digits=18, decimal_places=2, null=True, blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.PLANNED, choices=PLAN_ITEM_STATUS_CHOICES)
    source_type = models.CharField(
        'مصدر البند', max_length=20, default='Need',
        choices=[('Need', 'من احتياج'), ('CentralInitiative', 'مبادرة مركزية')],
    )
    initiative_reason = models.TextField('مبرر المبادرة', blank=True)
    completed_count = models.PositiveIntegerField('استكملوا التدريب', default=0)
    passed_count = models.PositiveIntegerField('اجتازوا', default=0)
    actual_cost = models.DecimalField('التكلفة الفعلية', max_digits=18, decimal_places=2, default=0)
    notes = models.TextField('ملاحظات', blank=True)
    sort_order = models.PositiveIntegerField('ترتيب العرض', default=0, db_index=True)
    units = models.ManyToManyField('accounts.OrgUnit', blank=True, related_name='plan_items', verbose_name='الوحدات المستهدفة')
    jobs = models.ManyToManyField(JobTitle, blank=True, related_name='plan_items', verbose_name='الوظائف المستهدفة')
    needs = models.ManyToManyField(TrainingNeed, through='PlanItemNeed', blank=True, related_name='plan_items')

    class Meta:
        ordering = ['plan', 'sort_order', 'created_at', 'pk']
        indexes = [models.Index(fields=['plan', 'status'])]
        verbose_name = 'بند خطة'
        verbose_name_plural = 'بنود الخطط'

    def __str__(self) -> str:
        return self.title

    def _initiative_settings(self):
        try:
            return self.initiative_settings
        except PlanItemInitiativeSettings.DoesNotExist:
            return None

    @property
    def target_count(self):
        settings = self._initiative_settings() if self.source_type == 'CentralInitiative' else None
        if settings:
            return settings.target_count
        return sum(link.allocated_count or 0 for link in self.need_links.all())

    @property
    def groups_count(self):
        settings = self._initiative_settings() if self.source_type == 'CentralInitiative' else None
        if settings:
            return settings.groups_count
        if not self.pk:
            return 0
        return EventGroup.objects.filter(
            event__plan_item_id=self.pk,
        ).exclude(status=Statuses.CANCELLED).exclude(
            event__status=Statuses.CANCELLED).count()

    @property
    def delivery_type(self):
        settings = self._initiative_settings() if self.source_type == 'CentralInitiative' else None
        if settings:
            return settings.delivery_type
        if self.program and self.program.allowed_delivery_type in {NameOf.INTERNAL, NameOf.EXTERNAL}:
            return self.program.allowed_delivery_type
        return NameOf.INTERNAL

    @property
    def priority(self):
        settings = self._initiative_settings() if self.source_type == 'CentralInitiative' else None
        if settings:
            return settings.priority
        priority_rank = {NameOf.HIGH: 0, NameOf.MEDIUM: 1, NameOf.LOW: 2}
        priorities = [
            link.need.final_priority or link.need.priority
            for link in self.need_links.select_related('need')
        ]
        return min(priorities, key=lambda value: priority_rank.get(value, 3)) if priorities else NameOf.MEDIUM

    def get_delivery_type_display(self):
        return dict([(NameOf.INTERNAL, 'داخلي'), (NameOf.EXTERNAL, 'خارجي')]).get(
            self.delivery_type, self.delivery_type)

    def get_priority_display(self):
        return dict(PRIORITY_CHOICES).get(self.priority, self.priority)

    def allocation_usage(self, exclude_event_id=None):
        events = TrainingEvent.objects.filter(plan_item=self).exclude(status=Statuses.CANCELLED)
        if exclude_event_id:
            events = events.exclude(pk=exclude_event_id)
        allocated_target = events.aggregate(total=Sum('target_count'))['total'] or 0
        allocated_groups = EventGroup.objects.filter(event__in=events).exclude(
            status=Statuses.CANCELLED).count()
        return allocated_target, allocated_groups

    def validate_event_allocation(self, target_count, start_date, end_date, delivery_type,
                                  program, existing=None, allow_duplicate=False, required_groups=1):
        if self.plan.status not in {Statuses.APPROVED, Statuses.IN_PROGRESS}:
            return 'لا يمكن إنشاء حدث من بند خطة غير معتمدة.'
        if target_count <= 0:
            return 'العدد المستهدف مطلوب.'
        if end_date < start_date:
            return 'تاريخ النهاية يجب أن يكون بعد تاريخ البداية.'
        if program.status != Statuses.APPROVED:
            return 'لا يمكن إنشاء حدث إلا لبرنامج معتمد.'
        if program.allowed_delivery_type not in {delivery_type, NameOf.BOTH}:
            return 'نوع التنفيذ غير مسموح به في البرنامج المختار.'
        if self.program_id != program.pk:
            return 'بند الخطة لا يخص البرنامج المحدد.'

        same_item = existing is not None and existing.plan_item_id == self.pk
        allocated_target, allocated_groups = self.allocation_usage(existing.pk if existing else None)
        available_target = self.target_count - allocated_target
        if target_count > available_target:
            return (f'مجموع الأحداث المرتبطة بالبند يتجاوز العدد المخطط ({self.target_count})؛ '
                    f'الحد الأقصى لهذا الحدث {max(0, available_target)}.')
        if not same_item and self.source_type == 'CentralInitiative':
            if existing is not None:
                required_groups = existing.groups.exclude(status=Statuses.CANCELLED).count()
            if required_groups > self.groups_count - allocated_groups:
                return (f'لا توجد مجموعات متبقية في بند الخطة ({self.groups_count})؛ '
                        f'المتبقي {max(0, self.groups_count - allocated_groups)}.')

        period_from = max(filter(None, [self.period_from, self.plan.start_date]), default=None)
        period_to = min(filter(None, [self.period_to, self.plan.end_date]), default=None)
        if period_from and start_date < period_from:
            return f'تاريخ بداية الحدث يسبق فترة بند الخطة ({period_from:%Y/%m/%d}).'
        if period_to and end_date > period_to:
            return f'تاريخ نهاية الحدث يتجاوز فترة بند الخطة ({period_to:%Y/%m/%d}).'
        if self.source_type == 'CentralInitiative' and delivery_type != self.delivery_type:
            return 'نوع تنفيذ الحدث يجب أن يطابق نوع بند الخطة.'

        duplicate = TrainingEvent.objects.filter(
            plan_item=self, program=program, start_date=start_date, end_date=end_date,
        ).exclude(status=Statuses.CANCELLED)
        if existing:
            duplicate = duplicate.exclude(pk=existing.pk)
        if not allow_duplicate and duplicate.exists():
            return 'يوجد حدث مرتبط بنفس البند والبرنامج والفترة.'
        if existing:
            groups = existing.groups.exclude(status=Statuses.CANCELLED)
            if groups.filter(capacity__gt=target_count).exists():
                return 'العدد المستهدف الجديد أقل من سعة مجموعات الحدث.'
            if (groups.filter(start_date__lt=start_date).exists()
                    or groups.filter(end_date__gt=end_date).exists()):
                return 'الفترة الجديدة لا تشمل جميع مواعيد مجموعات الحدث.'
        return None

    @classmethod
    def execution_metrics(cls, items):
        items = list(items)
        item_ids = [item.id for item in items]
        metrics = {
            item_id: {
                'events': 0, 'active_events': 0, 'groups': 0,
                'completed': 0, 'passed': 0, 'actual': 0,
            }
            for item_id in item_ids
        }
        if not item_ids:
            return metrics

        events = list(TrainingEvent.objects.filter(plan_item_id__in=item_ids)
                      .values('id', 'plan_item_id', 'status'))
        event_ids = [event['id'] for event in events]
        active_event_ids = {event['id'] for event in events if event['status'] != Statuses.CANCELLED}
        for event in events:
            metrics[event['plan_item_id']]['events'] += 1
            if event['id'] in active_event_ids:
                metrics[event['plan_item_id']]['active_events'] += 1

        group_rows = EventGroup.objects.filter(
            event_id__in=active_event_ids,
        ).exclude(status=Statuses.CANCELLED).values(
            'event__plan_item_id',
        ).annotate(total=Count('pk'))
        for row in group_rows:
            metrics[row['event__plan_item_id']]['groups'] += row['total']

        results = active_results(TrainingResult.objects.filter(
            event_id__in=active_event_ids, approved=True, status__in=['Passed', 'Failed']))
        result_rows = results.order_by().values('event__plan_item_id').annotate(
            completed=Count('employee_file_number', distinct=True),
            passed=Count('employee_file_number', distinct=True, filter=Q(status='Passed')),
        )
        for row in result_rows:
            metrics[row['event__plan_item_id']].update(completed=row['completed'], passed=row['passed'])

        cost_rows = EventCost.objects.filter(event_id__in=event_ids).values(
            'event__plan_item_id').annotate(total=Sum('actual_cost'))
        for row in cost_rows:
            metrics[row['event__plan_item_id']]['actual'] = row['total'] or 0
        return metrics

    @classmethod
    def refresh_many(cls, items, persist=False):
        items = list(items)
        metrics = cls.execution_metrics(items)
        plans = {}
        for item in items:
            values = metrics[item.id]
            item.completed_count = values['completed']
            item.passed_count = values['passed']
            item.actual_cost = values['actual']
            item.status = (Statuses.COMPLETED if item.target_count > 0
                           and values['completed'] >= item.target_count
                           else Statuses.IN_PROGRESS if values['active_events'] else Statuses.PLANNED)
            if persist:
                item.save(update_fields=['status', 'completed_count', 'passed_count',
                                         'actual_cost', 'updated_at'])
                plans[item.plan_id] = item.plan
        if persist:
            active_plans = set(TrainingEvent.objects.filter(plan_item__plan_id__in=plans)
                               .exclude(status=Statuses.CANCELLED).order_by()
                               .values_list('plan_item__plan_id', flat=True).distinct())
            for plan in plans.values():
                status = Statuses.IN_PROGRESS if plan.pk in active_plans else Statuses.APPROVED
                if plan.status in {Statuses.APPROVED, Statuses.IN_PROGRESS} and plan.status != status:
                    TrainingPlan.objects.filter(pk=plan.pk, status=plan.status).update(status=status)
                    plan.status = status

    def refresh_execution_metrics(self):
        self.refresh_many([self])


class PlanItemInitiativeSettings(BaseModel):
    plan_item = models.OneToOneField(
        TrainingPlanItem, on_delete=models.CASCADE, related_name='initiative_settings')
    delivery_type = models.CharField(
        'نوع التدريب', max_length=20, default=NameOf.INTERNAL,
        choices=[(NameOf.INTERNAL, 'داخلي'), (NameOf.EXTERNAL, 'خارجي')])
    target_count = models.PositiveIntegerField('العدد المستهدف', default=1)
    groups_count = models.PositiveIntegerField('عدد المجموعات', default=1)
    priority = models.CharField(
        'الأولوية', max_length=20, default=NameOf.MEDIUM, choices=PRIORITY_CHOICES)

    class Meta:
        verbose_name = 'إعدادات مبادرة بند الخطة'
        verbose_name_plural = 'إعدادات مبادرات بنود الخطة'


class PlanItemNeed(BaseModel):
    plan_item = models.ForeignKey(TrainingPlanItem, on_delete=models.CASCADE, related_name='need_links')
    need = models.ForeignKey(TrainingNeed, on_delete=models.PROTECT, related_name='plan_links')
    allocated_count = models.PositiveIntegerField('العدد المخصص', null=True, blank=True)

    class Meta:
        verbose_name = 'احتياج داخل بند خطة'
        verbose_name_plural = 'احتياجات بنود الخطة'
        constraints = [models.UniqueConstraint(fields=['plan_item', 'need'], name='uq_plan_item_need')]


class TrainingPlanVersion(BaseModel):
    plan = models.ForeignKey(TrainingPlan, on_delete=models.CASCADE, related_name='versions')
    version_no = models.PositiveIntegerField('الإصدار')
    issue_date = models.DateField('تاريخ الإصدار', default=date.today)
    change_reason = models.CharField('سبب التعديل', max_length=400, blank=True)
    status = models.CharField('الحالة', max_length=20, blank=True)
    name = models.CharField('اسم الخطة', max_length=200)
    snapshot = models.JSONField('النسخة المحفوظة', default=dict, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['plan', 'version_no'], name='uq_plan_version')]
        verbose_name = 'إصدار خطة'
        verbose_name_plural = 'إصدارات الخطط'


class TrainingEvent(AutoCodeModel):
    code_prefix = 'EVT'
    program = models.ForeignKey(TrainingProgram, on_delete=models.PROTECT, related_name='events', verbose_name='البرنامج')
    source = models.CharField('مصدر الحدث', max_length=20, default=NameOf.FROM_PLAN,
                              choices=[(NameOf.FROM_PLAN, 'من خطة'), (NameOf.EXCEPTIONAL, 'استثنائي')])
    plan_item = models.ForeignKey(TrainingPlanItem, null=True, blank=True, on_delete=models.SET_NULL, related_name='events')
    delivery_type = models.CharField('نوع التدريب', max_length=20, default=NameOf.INTERNAL, choices=DELIVERY_TYPE_CHOICES)
    delivery_mode = models.CharField('طريقة التنفيذ', max_length=20, default=NameOf.IN_PERSON, choices=DELIVERY_MODE_CHOICES)
    online_link = models.URLField('رابط التدريب', max_length=500, blank=True)
    name = models.CharField('اسم الحدث', max_length=200)
    start_date = models.DateField('تاريخ البداية')
    end_date = models.DateField('تاريخ النهاية')
    target_count = models.PositiveIntegerField('العدد المستهدف', default=1)
    owner_file_number = models.CharField('رقم ملف مسئول الحدث', max_length=30, blank=True)
    owner_name = models.CharField('مسئول الحدث', max_length=160, blank=True)
    exceptional_reason = models.TextField('مبرر التنفيذ الاستثنائي', blank=True)
    notes = models.TextField('ملاحظات', blank=True)
    status = models.CharField('الحالة', max_length=30, default=Statuses.DRAFT, choices=EVENT_STATUS_CHOICES)

    class Meta:
        ordering = ['-start_date', '-id']
        indexes = [
            models.Index(fields=['status', 'start_date']),
            models.Index(fields=['program', 'status']),
            models.Index(fields=['start_date', 'end_date']),
            models.Index(fields=['status', 'start_date', 'end_date']),
            models.Index(fields=['program', 'start_date']),
        ]
        verbose_name = 'حدث تدريبي'
        verbose_name_plural = 'الأحداث التدريبية'

    def __str__(self) -> str:
        return f'{self.code} — {self.name}'

    @property
    def total_capacity(self):
        return sum(group.capacity for group in self.groups.all()
                   if group.status != Statuses.CANCELLED)

    @property
    def confirmed_count(self):
        return self.nominations.filter(status='Confirmed').count()

    @property
    def status_tone(self):
        return {
            Statuses.DRAFT: 'muted', Statuses.PENDING_APPROVAL: 'warn', Statuses.APPROVED: 'ok',
            Statuses.OPEN_NOMINATION: 'info', Statuses.CLOSED_NOMINATION: 'warn',
            Statuses.IN_PROGRESS: 'info', Statuses.PENDING_RESULTS: 'warn',
            Statuses.COMPLETED: 'ok', Statuses.CLOSED: 'ok', Statuses.CANCELLED: 'danger',
        }.get(self.status, 'muted')

    @property
    def status_label(self):
        return dict(EVENT_STATUS_CHOICES).get(self.status, self.status)

    @property
    def total_estimated_cost(self):
        return sum((cost.estimated_total or 0) for cost in self.costs.all())

    @property
    def total_actual_cost(self):
        return sum((cost.actual_cost or 0) for cost in self.costs.all())


class EventGroup(AutoCodeModel):
    code_prefix = 'GRP'
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='groups', verbose_name='الحدث')
    name = models.CharField('اسم المجموعة', max_length=160)
    start_date = models.DateField('تاريخ البداية')
    end_date = models.DateField('تاريخ النهاية')
    capacity = models.PositiveIntegerField('السعة', default=1)
    delivery_type = models.CharField('نوع التنفيذ', max_length=20, default=NameOf.INTERNAL, choices=DELIVERY_TYPE_CHOICES)
    delivery_mode = models.CharField('طريقة التنفيذ', max_length=20, default=NameOf.IN_PERSON, choices=DELIVERY_MODE_CHOICES)
    center = models.ForeignKey(TrainingCenter, null=True, blank=True, on_delete=models.PROTECT, related_name='groups')
    hall = models.ForeignKey(Hall, null=True, blank=True, on_delete=models.PROTECT, related_name='groups')
    external_entity = models.ForeignKey(ExternalEntity, null=True, blank=True, on_delete=models.PROTECT, related_name='groups')
    contract = models.ForeignKey(Contract, null=True, blank=True, on_delete=models.PROTECT, related_name='groups')
    external_location = models.CharField('موقع التدريب الخارجي', max_length=300, blank=True)
    notes = models.TextField('ملاحظات', blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.PLANNED, choices=DELIVERY_STATUS_CHOICES)

    class Meta:
        ordering = ['event', 'start_date', 'name']
        constraints = [models.UniqueConstraint(fields=['event', 'code'], name='uq_event_group_code')]
        indexes = [
            models.Index(fields=['event', 'status']),
            models.Index(fields=['start_date', 'end_date']),
            models.Index(fields=['center', 'hall']),
            models.Index(fields=['event', 'start_date']),
            models.Index(fields=['center', 'hall', 'start_date']),
        ]
        verbose_name = 'مجموعة تنفيذ'
        verbose_name_plural = 'مجموعات التنفيذ'

    def __str__(self) -> str:
        return f'{self.code} — {self.name}'


class EventDay(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='days', verbose_name='المجموعة')
    date = models.DateField('التاريخ')
    title = models.CharField('عنوان اليوم', max_length=200, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        ordering = ['group', 'date']
        constraints = [models.UniqueConstraint(fields=['group', 'date'], name='uq_event_day')]
        indexes = [models.Index(fields=['group', 'date'])]
        verbose_name = 'يوم تدريبي'
        verbose_name_plural = 'أيام التدريب'

    def __str__(self) -> str:
        return f'{self.group.name} — {self.date}'


class EventSession(BaseModel):
    ACTIVITY_CHOICES = _choices(
        ('Lecture', 'محاضرة'), ('Workshop', 'ورشة عمل'), ('Practical', 'تدريب عملي'),
        ('Break', 'استراحة'), ('Exam', 'اختبار'), ('Other', 'أخرى'),
    )
    EXECUTION_CHOICES = _choices(
        ('Pending', 'لم يبدأ التنفيذ'), ('Executed', 'نُفذت'),
        ('NotExecuted', 'لم تُنفذ'), ('Rescheduled', 'أُعيد جدولتها'),
    )
    day = models.ForeignKey(EventDay, on_delete=models.CASCADE, related_name='sessions', verbose_name='اليوم')
    activity_type = models.CharField('نوع النشاط', max_length=20, default='Lecture', choices=ACTIVITY_CHOICES)
    title = models.CharField('عنوان النشاط', max_length=200)
    start_time = models.TimeField('وقت البداية', null=True, blank=True)
    end_time = models.TimeField('وقت النهاية', null=True, blank=True)
    trainer = models.ForeignKey(Trainer, null=True, blank=True, on_delete=models.PROTECT, related_name='sessions')
    material = models.ForeignKey(ScientificMaterial, null=True, blank=True, on_delete=models.PROTECT, related_name='sessions')
    material_version = models.ForeignKey(MaterialVersion, null=True, blank=True, on_delete=models.PROTECT, related_name='sessions')
    counts_as_training = models.BooleanField('يحتسب في ساعات التدريب', default=True)
    execution_status = models.CharField('حالة التنفيذ', max_length=20, default='Pending', choices=EXECUTION_CHOICES)
    actual_start_time = models.TimeField('وقت البدء الفعلي', null=True, blank=True)
    actual_end_time = models.TimeField('وقت الانتهاء الفعلي', null=True, blank=True)
    rescheduled_date = models.DateField('تاريخ إعادة الجدولة', null=True, blank=True)
    unexecuted_reason = models.CharField('سبب عدم التنفيذ/إعادة الجدولة', max_length=400, blank=True)
    executed_by = models.CharField('سجّل التنفيذ', max_length=150, blank=True)
    executed_at = models.DateTimeField('تاريخ تسجيل التنفيذ', null=True, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        ordering = ['day', 'start_time']
        indexes = [models.Index(fields=['day', 'start_time'])]
        verbose_name = 'جلسة تدريبية'
        verbose_name_plural = 'الجلسات التدريبية'

    def __str__(self) -> str:
        return self.title

    @property
    def hours(self):
        if not self.start_time or not self.end_time or not self.counts_as_training:
            return Decimal('0')
        start = self.start_time.hour * 60 + self.start_time.minute
        end = self.end_time.hour * 60 + self.end_time.minute
        return max(Decimal('0'), (Decimal(end - start) / 60).quantize(Decimal('0.01')))

    def execution_interval(self):
        start = self.actual_start_time or self.start_time
        end = self.actual_end_time or self.end_time
        if not start or not end or end <= start or bool(self.actual_start_time) != bool(self.actual_end_time):
            raise ValueError(f'الجلسة {self.pk}: أكمل وقت التنفيذ الصحيح قبل احتساب المكافأة.')
        return start, end

    @staticmethod
    def execution_seconds(sessions):
        """مدة التنفيذ للشخص بالثواني، مع احتساب الوقت المتداخل مرة واحدة يوميًا."""
        intervals = sorted((session.day.date, *session.execution_interval()) for session in sessions)
        seconds = 0
        previous_date = None
        covered_until = 0
        for day, start, end in intervals:
            if day != previous_date:
                previous_date, covered_until = day, 0
            start_seconds = start.hour * 3600 + start.minute * 60 + start.second
            end_seconds = end.hour * 3600 + end.minute * 60 + end.second
            seconds += max(0, end_seconds - max(start_seconds, covered_until))
            covered_until = max(covered_until, end_seconds)
        return seconds

    @property
    def actual_hours(self):
        """الساعات الفعلية المنفذة: من الأوقات الفعلية إن وُجدت وإلا المخططة."""
        if self.execution_status == 'NotExecuted':
            return Decimal('0')
        start = self.actual_start_time or self.start_time
        end = self.actual_end_time or self.end_time
        if not start or not end or not self.counts_as_training:
            return Decimal('0')
        minutes = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
        if minutes < 0:
            minutes += 24 * 60
        return max(Decimal('0'), (Decimal(minutes) / 60).quantize(Decimal('0.01')))


class GroupTrainer(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='trainers', verbose_name='المجموعة')
    trainer = models.ForeignKey(Trainer, null=True, blank=True, on_delete=models.PROTECT, related_name='group_assignments')
    trainer_file_number = models.CharField('رقم ملف المدرب', max_length=30, blank=True)
    trainer_name = models.CharField('اسم المدرب', max_length=160, blank=True)
    assignment_type = models.CharField('نوع المدرب', max_length=20, default='Internal',
                                       choices=[('Internal', 'مدرب داخلي'), ('External', 'مدرب خارجي')])
    calculated_hours = models.DecimalField('الساعات المحتسبة', max_digits=8, decimal_places=2, default=0)
    calculated_days = models.PositiveSmallIntegerField('أيام التدريب المحتسبة', default=0)
    confirmation_status = models.CharField('حالة التأكيد', max_length=20, default='Pending',
                                           choices=[('Pending', 'بانتظار التأكيد'), ('Confirmed', 'مؤكد')])
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'trainer'], name='uq_group_trainer')]
        verbose_name = 'مدرب مجموعة'
        verbose_name_plural = 'مدربو المجموعات'


class GroupCoordinator(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='coordinators', verbose_name='المجموعة')
    coordinator = models.ForeignKey(Coordinator, null=True, blank=True, on_delete=models.PROTECT, related_name='group_assignments')
    coordinator_file_number = models.CharField('رقم الملف', max_length=30, blank=True)
    name = models.CharField('اسم المنسق', max_length=160, blank=True)
    role = models.CharField('الدور', max_length=20, default='Primary',
                            choices=[('Primary', 'رئيسي'), ('Alternate', 'بديل')])
    calculated_hours = models.DecimalField('الساعات المحتسبة', max_digits=8, decimal_places=2, default=0)
    calculated_days = models.PositiveSmallIntegerField('أيام التدريب المحتسبة', default=0)
    from_date = models.DateField('من تاريخ', null=True, blank=True)
    to_date = models.DateField('إلى تاريخ', null=True, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'coordinator'], name='uq_group_coordinator')]
        verbose_name = 'منسق مجموعة'
        verbose_name_plural = 'منسقو المجموعات'


class GroupEquipment(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='equipment', verbose_name='المجموعة')
    equipment_type = models.ForeignKey(EquipmentType, on_delete=models.PROTECT, related_name='group_items')
    required_qty = models.PositiveIntegerField('الكمية المطلوبة', default=0)
    available_qty = models.PositiveIntegerField('الكمية المتاحة', default=0)
    supply_source = models.CharField('مصدر التوفير', max_length=20, default='Center',
                                     choices=[('Center', 'المركز'), ('OtherCenter', 'مركز آخر'), ('External', 'خارجي')])
    supply_center = models.ForeignKey(TrainingCenter, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='supply_groups', verbose_name='مركز التوفير')
    status = models.CharField('الحالة', max_length=20, default='Required',
                              choices=[('Required', 'مطلوب'), ('Reserved', 'تم الحجز'), ('Ready', 'جاهز')])
    responsible_file_number = models.CharField('رقم ملف المسئول', max_length=30, blank=True)
    responsible_name = models.CharField('مسئول التجهيز', max_length=160, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'equipment_type'], name='uq_group_equipment')]
        verbose_name = 'تجهيز مجموعة'
        verbose_name_plural = 'تجهيزات المجموعات'

    @property
    def shortage_qty(self):
        return max(0, self.required_qty - self.available_qty)


class GroupMaterial(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='materials', verbose_name='المجموعة')
    material = models.ForeignKey(ScientificMaterial, on_delete=models.PROTECT, related_name='group_items')
    material_version = models.ForeignKey(MaterialVersion, null=True, blank=True, on_delete=models.PROTECT, related_name='group_items')
    access_level = models.CharField('صلاحية الاطلاع', max_length=40, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'material'], name='uq_group_material')]
        verbose_name = 'مادة مجموعة'
        verbose_name_plural = 'مواد المجموعات'


class EventTargetUnit(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='target_units', verbose_name='الحدث')
    org_unit_code = models.CharField('كود الوحدة', max_length=30)
    org_unit_name = models.CharField('الوحدة', max_length=160)
    include_sub_units = models.BooleanField('تشمل الوحدات التابعة', default=True)
    required_count = models.PositiveIntegerField('العدد المطلوب', default=1)
    last_nomination_date = models.DateTimeField('آخر موعد للترشيح', null=True, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)
    jobs = models.ManyToManyField(JobTitle, blank=True, related_name='event_targets', verbose_name='الوظائف المستهدفة')
    groups = models.ManyToManyField(EventGroup, through='GroupTargetAllocation', blank=True,
                                   related_name='target_units', verbose_name='مجموعات التنفيذ')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['event', 'org_unit_code'], name='uq_event_target_unit')]
        indexes = [models.Index(fields=['event', 'org_unit_code'])]
        verbose_name = 'وحدة مستهدفة'
        verbose_name_plural = 'الوحدات المستهدفة'

    def __str__(self) -> str:
        return self.org_unit_name


class GroupTargetAllocation(models.Model):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='unit_allocations')
    target_unit = models.ForeignKey(EventTargetUnit, on_delete=models.CASCADE, related_name='group_allocations')
    allocated_count = models.PositiveIntegerField('العدد المخصص', default=0)

    @staticmethod
    def quota_error(group, target_unit, exclude_nomination=None):
        allocations = group.unit_allocations.all()
        if not allocations.exists():
            return None  # Existing events retain their workflow until their quotas are configured.
        allocation = allocations.filter(target_unit=target_unit).first() if target_unit else None
        if allocation is None or allocation.allocated_count <= 0:
            return 'الوحدة غير موزعة على هذه المجموعة؛ راجع توزيع الوحدات أولًا.'
        confirmed = group.nominations.filter(target_unit=target_unit, status='Confirmed')
        if exclude_nomination:
            confirmed = confirmed.exclude(pk=exclude_nomination)
        if confirmed.count() >= allocation.allocated_count:
            return 'اكتملت حصة الوحدة داخل هذه المجموعة.'
        if target_unit.nominations.filter(status='Confirmed').exclude(pk=exclude_nomination).count() >= target_unit.required_count:
            return 'اكتملت حصة الوحدة داخل الحدث.'
        return None

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'target_unit'], name='uq_group_target_allocation')]


class EventCost(BaseModel):
    COST_ITEMS = _choices(
        ('TrainerFees', 'أتعاب المدربين'), ('ExternalEntities', 'تكاليف الجهات الخارجية'),
        ('Transport', 'انتقالات'), ('Accommodation', 'إقامة'), ('Hospitality', 'ضيافة'),
        ('Materials', 'مواد علمية'), ('Equipment', 'تجهيزات'), ('Halls', 'قاعات'),
        ('ExamFees', 'رسوم اختبارات وشهادات'), ('Misc', 'مصروفات أخرى'),
    )
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='costs', verbose_name='الحدث')
    group = models.ForeignKey(EventGroup, null=True, blank=True, on_delete=models.CASCADE, related_name='costs')
    cost_item = models.CharField('بند التكلفة', max_length=30, choices=COST_ITEMS)
    charge_entity = models.CharField('جهة التحميل', max_length=160, blank=True)
    quantity = models.DecimalField('الكمية', max_digits=10, decimal_places=2, default=1)
    unit_cost = models.DecimalField('تكلفة الوحدة', max_digits=18, decimal_places=2, default=0)
    estimated_total = models.DecimalField('الإجمالي التقديري', max_digits=18, decimal_places=2, default=0)
    actual_cost = models.DecimalField('التكلفة الفعلية', max_digits=18, decimal_places=2, default=0)
    currency = models.CharField('العملة', max_length=3, default='EGP')
    contract = models.ForeignKey(Contract, null=True, blank=True, on_delete=models.SET_NULL, related_name='costs')
    reference_no = models.CharField('المرجع المالي', max_length=80, blank=True)
    attachment = models.FileField('مرفق', upload_to='costs/%Y/%m/', blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        ordering = ['event', 'cost_item']
        indexes = [models.Index(fields=['event', 'cost_item']), models.Index(fields=['group'])]
        verbose_name = 'تكلفة حدث'
        verbose_name_plural = 'تكاليف الأحداث'


class EventStateHistory(models.Model):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='history')
    from_status = models.CharField('من حالة', max_length=30, blank=True)
    to_status = models.CharField('إلى حالة', max_length=30)
    reason = models.CharField('السبب', max_length=500, blank=True)
    actor = models.CharField('المنفذ', max_length=150, blank=True)
    at = models.DateTimeField('التاريخ', auto_now_add=True, db_index=True)

    @property
    def from_status_label(self):
        return dict(EVENT_STATUS_CHOICES).get(self.from_status, self.from_status)

    @property
    def to_status_label(self):
        return dict(EVENT_STATUS_CHOICES).get(self.to_status, self.to_status)

    class Meta:
        ordering = ['-at']
        indexes = [models.Index(fields=['event', 'at'])]
        verbose_name = 'انتقال حالة حدث'
        verbose_name_plural = 'انتقالات حالات الأحداث'


class EventChangeRequest(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='change_requests')
    reason = models.TextField('سبب التعديل')
    previous_data = models.JSONField('البيانات السابقة', default=dict, blank=True)
    new_data = models.JSONField('البيانات الجديدة', default=dict, blank=True)
    requested_by = models.CharField('مقدم الطلب', max_length=150, blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.DRAFT,
                              choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
                                       (Statuses.APPROVED, 'معتمد'), (Statuses.REJECTED, 'مرفوض')])
    approved_by = models.CharField('المعتمد', max_length=150, blank=True)
    approved_at = models.DateTimeField('تاريخ الاعتماد', null=True, blank=True)
    start_date = models.DateField('تاريخ البداية الجديد', null=True, blank=True)
    end_date = models.DateField('تاريخ النهاية الجديد', null=True, blank=True)
    target_count = models.PositiveIntegerField('العدد المستهدف الجديد', null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'طلب تعديل حدث'
        verbose_name_plural = 'طلبات تعديل الأحداث'


class NominationRequest(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='nomination_requests', verbose_name='الحدث')
    target_unit = models.ForeignKey(EventTargetUnit, null=True, blank=True, on_delete=models.SET_NULL, related_name='nomination_requests')
    org_unit_code = models.CharField('كود الوحدة', max_length=30)
    org_unit_name = models.CharField('الوحدة', max_length=160)
    manager_file_number = models.CharField('رقم ملف المدير', max_length=30, blank=True)
    manager_name = models.CharField('المدير', max_length=160, blank=True)
    manager_username = models.CharField('مستخدم المدير', max_length=150, blank=True, db_index=True)
    requested_count = models.PositiveIntegerField('العدد المطلوب', default=1)
    deadline = models.DateTimeField('آخر موعد', null=True, blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.OPEN,
                              choices=[(Statuses.OPEN, 'مفتوح'), ('Completed', 'مكتمل'),
                                       (Statuses.CLOSED, 'مغلق'), (Statuses.CANCELLED, 'ملغى')])
    notes = models.CharField('ملاحظات', max_length=500, blank=True)
    completed_at = models.DateTimeField('تاريخ الاكتمال', null=True, blank=True)
    completed_by = models.CharField('أكمله', max_length=150, blank=True)
    closed_at = models.DateTimeField('تاريخ الإغلاق', null=True, blank=True)
    closed_by = models.CharField('أغلقه', max_length=150, blank=True)
    close_reason = models.CharField('سبب الإغلاق', max_length=500, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['event', 'org_unit_code'], name='uq_nomination_request_unit')]
        indexes = [
            models.Index(fields=['event', 'status']),
            models.Index(fields=['manager_username', 'status']),
            models.Index(fields=['org_unit_code', 'status']),
        ]
        verbose_name = 'طلب ترشيح'
        verbose_name_plural = 'طلبات الترشيح'

    def __str__(self) -> str:
        return f'{self.event.code} — {self.org_unit_name}'

    @property
    def confirmed_count(self):
        return self.event.nominations.filter(
            org_unit_code=self.org_unit_code, status='Confirmed',
        ).count()

    @property
    def delegated_count(self):
        return self.delegates.filter(status='Active').aggregate(total=models.Sum('quota'))['total'] or 0

    @property
    def remaining_count(self):
        return max(0, self.requested_count - self.confirmed_count - self.delegated_count)


class NominationRequestDelegate(BaseModel):
    request = models.ForeignKey(NominationRequest, on_delete=models.CASCADE, related_name='delegates')
    username = models.CharField('اسم المستخدم', max_length=150)
    full_name = models.CharField('الاسم', max_length=160, blank=True)
    employee_file_number = models.CharField('الرقم الوظيفي', max_length=30, blank=True)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True)
    org_unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    quota = models.PositiveIntegerField('الحصة المفوضة', default=1)
    status = models.CharField('الحالة', max_length=20, default='Active',
                              choices=[('Active', 'ساري'), ('Completed', 'مكتمل'),
                                       ('Revoked', 'مسحوب'), ('Expired', 'منتهي')])
    delegated_by = models.CharField('فوّضه', max_length=150, blank=True)
    delegated_at = models.DateTimeField('تاريخ التفويض', auto_now_add=True)
    expires_at = models.DateTimeField('ينتهي في', null=True, blank=True)
    note = models.CharField('ملاحظة', max_length=400, blank=True)
    jobs = models.ManyToManyField(JobTitle, through='NominationRequestDelegateJob', blank=True,
                                  related_name='delegations', verbose_name='الوظائف')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['request', 'username'], name='uq_nomination_delegate')]
        indexes = [models.Index(fields=['username', 'status'])]
        verbose_name = 'تفويض ترشيح'
        verbose_name_plural = 'تفويضات الترشيح'

    @property
    def used_count(self):
        return self.nominations.exclude(status='Cancelled').count()


class NominationRequestDelegateJob(models.Model):
    delegate = models.ForeignKey(NominationRequestDelegate, on_delete=models.CASCADE, related_name='job_quotas')
    job_title = models.ForeignKey(JobTitle, on_delete=models.PROTECT)
    quota = models.PositiveIntegerField('الحصة', null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['delegate', 'job_title'], name='uq_delegate_job')]
        verbose_name = 'حصة وظيفية للتفويض'
        verbose_name_plural = 'حصص التفويض الوظيفية'


class Nomination(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='nominations', verbose_name='الحدث')
    group = models.ForeignKey(EventGroup, on_delete=models.PROTECT, related_name='nominations', verbose_name='المجموعة')
    target_unit = models.ForeignKey(EventTargetUnit, null=True, blank=True, on_delete=models.SET_NULL, related_name='nominations')
    employee_file_number = models.CharField('رقم الملف', max_length=30)
    employee_name = models.CharField('اسم الموظف', max_length=160)
    job_title = models.CharField('الوظيفة', max_length=160, blank=True)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True)
    org_unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    status = models.CharField('حالة الترشيح', max_length=20, default='Pending', choices=NOMINATION_STATUS_CHOICES)
    is_waitlist = models.BooleanField('قائمة انتظار', default=False)
    confirmed_at = models.DateTimeField('تاريخ التأكيد', null=True, blank=True)
    nominated_by = models.CharField('رشحه', max_length=150, blank=True)
    notes = models.CharField('ملاحظات', max_length=500, blank=True)
    original_nomination = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                            related_name='replacements')
    apology_reason = models.CharField('سبب الاعتذار', max_length=400, blank=True)
    request_delegate = models.ForeignKey(NominationRequestDelegate, null=True, blank=True,
                                         on_delete=models.SET_NULL, related_name='nominations')
    job_title_ref = models.ForeignKey(JobTitle, null=True, blank=True, on_delete=models.SET_NULL, related_name='nominations')

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['event', 'employee_file_number'], name='uq_event_employee_nomination')]
        indexes = [
            models.Index(fields=['event', 'status']),
            models.Index(fields=['group', 'status']),
            models.Index(fields=['employee_file_number', 'event']),
            models.Index(fields=['org_unit_code', 'status']),
            models.Index(fields=['event', 'org_unit_code', 'status']),
        ]
        verbose_name = 'ترشيح'
        verbose_name_plural = 'الترشيحات'

    def __str__(self) -> str:
        return f'{self.employee_name} — {self.event.code}'


class NominationDelegation(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='delegations')
    from_org_unit_code = models.CharField('من وحدة', max_length=30)
    from_manager_file_number = models.CharField('رقم ملف المدير', max_length=30, blank=True)
    from_manager_name = models.CharField('اسم المدير', max_length=160, blank=True)
    to_org_unit_code = models.CharField('إلى وحدة', max_length=30)
    to_org_unit_name = models.CharField('اسم الوحدة', max_length=160, blank=True)
    to_manager_file_number = models.CharField('رقم ملف المدير المفوض', max_length=30, blank=True)
    to_manager_name = models.CharField('المدير المفوض', max_length=160, blank=True)
    delegated_count = models.PositiveIntegerField('العدد المفوض', default=1)
    deadline = models.DateTimeField('آخر موعد', null=True, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)
    status = models.CharField('الحالة', max_length=20, default='Active')

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['event', 'status'])]
        verbose_name = 'تفويض ترشيح مباشر'
        verbose_name_plural = 'تفويضات الترشيح المباشرة'


class NominationApology(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='apologies')
    nomination = models.ForeignKey(Nomination, on_delete=models.CASCADE, related_name='apologies')
    type = models.CharField('نوع الطلب', max_length=20, default='Apology',
                            choices=[('Apology', 'اعتذار'), ('Substitution', 'استبدال')])
    reason = models.CharField('السبب', max_length=40, default='Other')
    notes = models.CharField('ملاحظات', max_length=500, blank=True)
    attachment = models.FileField('مرفق', upload_to='apologies/%Y/%m/', blank=True)
    substitute_file_number = models.CharField('رقم ملف البديل', max_length=30, blank=True)
    substitute_name = models.CharField('اسم البديل', max_length=160, blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.PENDING_APPROVAL,
                              choices=[(Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
                                       (Statuses.APPROVED, 'معتمد'), (Statuses.REJECTED, 'مرفوض')])
    decided_by = models.CharField('البت بواسطة', max_length=150, blank=True)
    decided_at = models.DateTimeField('تاريخ البت', null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['event', 'status']), models.Index(fields=['nomination', 'status'])]
        verbose_name = 'اعتذار/استبدال'
        verbose_name_plural = 'الاعتذارات والاستبدالات'


class AttendanceSheet(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='attendance_sheets')
    day = models.ForeignKey(EventDay, on_delete=models.CASCADE, related_name='attendance_sheets')
    notes = models.CharField('ملاحظات', max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['group', 'day'], name='uq_attendance_sheet_day')]
        verbose_name = 'كشف حضور'
        verbose_name_plural = 'كشوف الحضور'

    def __str__(self) -> str:
        return f'{self.group.name} — {self.day.date}'


class AttendanceRecord(BaseModel):
    sheet = models.ForeignKey(AttendanceSheet, on_delete=models.CASCADE, related_name='records')
    nomination = models.ForeignKey(Nomination, null=True, blank=True, on_delete=models.SET_NULL, related_name='attendance')
    employee_file_number = models.CharField('رقم الملف', max_length=30)
    employee_name = models.CharField('اسم الموظف', max_length=160)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True)
    org_unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    status = models.CharField('حالة الحضور', max_length=20, default='Present', choices=ATTENDANCE_STATUS_CHOICES)
    check_in = models.TimeField('وقت الحضور', null=True, blank=True)
    check_out = models.TimeField('وقت الانصراف', null=True, blank=True)
    actual_hours = models.DecimalField('الساعات الفعلية', max_digits=6, decimal_places=2, default=0)
    notes = models.CharField('ملاحظات', max_length=300, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['sheet', 'employee_file_number'], name='uq_attendance_record')]
        indexes = [models.Index(fields=['employee_file_number', 'status'])]
        verbose_name = 'سجل حضور'
        verbose_name_plural = 'سجلات الحضور'


class GroupReadiness(BaseModel):
    group = models.OneToOneField(EventGroup, on_delete=models.CASCADE, related_name='readiness')
    hall_ready = models.BooleanField('القاعة جاهزة', default=False)
    equipment_ready = models.BooleanField('التجهيزات جاهزة', default=False)
    trainer_ready = models.BooleanField('المدربون جاهزون', default=False)
    notes = models.CharField('ملاحظات', max_length=500, blank=True)
    confirmed_by = models.CharField('أكّدها', max_length=150, blank=True)
    confirmed_at = models.DateTimeField('تاريخ التأكيد', null=True, blank=True)

    class Meta:
        verbose_name = 'جاهزية مجموعة'
        verbose_name_plural = 'جاهزية المجموعات'


class GroupIssue(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='issues')
    category = models.CharField('التصنيف', max_length=40, default='Other', choices=_choices(
        ('Hall', 'القاعة'), ('Equipment', 'التجهيزات'), ('Trainer', 'المدربون'),
        ('Material', 'المواد'), ('Organizational', 'تنظيمية'), ('Technical', 'فنية'), ('Other', 'أخرى'),
    ))
    description = models.TextField('الوصف')
    status = models.CharField('الحالة', max_length=20, default='Open',
                              choices=[('Open', 'مفتوحة'), ('Resolved', 'محلولة'), ('Closed', 'مغلقة')])
    resolution = models.TextField('الحل', blank=True)
    reported_by = models.CharField('أبلغ عنها', max_length=150, blank=True)
    resolved_by = models.CharField('حُلّت بواسطة', max_length=150, blank=True)
    resolved_at = models.DateTimeField('تاريخ الحل', null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['group', 'status'])]
        verbose_name = 'مشكلة تشغيلية'
        verbose_name_plural = 'المشكلات التشغيلية'


class GroupCompletionReport(BaseModel):
    group = models.OneToOneField(EventGroup, on_delete=models.CASCADE, related_name='completion_report')
    trainees_count = models.PositiveIntegerField('عدد المتدربين', default=0)
    actual_hours = models.DecimalField('الساعات الفعلية', max_digits=8, decimal_places=2, default=0)
    attendance_percent = models.DecimalField('نسبة الحضور', max_digits=6, decimal_places=2, default=0)
    notes = models.TextField('ملاحظات', blank=True)
    submitted_by = models.CharField('أُرسل بواسطة', max_length=150, blank=True)
    submitted_at = models.DateTimeField('تاريخ الإرسال', null=True, blank=True)

    class Meta:
        verbose_name = 'تقرير إتمام مجموعة'
        verbose_name_plural = 'تقارير إتمام المجموعات'


class AssessmentTest(BaseModel):
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='tests')
    name = models.CharField('اسم الاختبار', max_length=200)
    test_type = models.CharField('نوع الاختبار', max_length=20, default='Written',
                                 choices=[('Written', 'تحريري'), ('Practical', 'عملي'),
                                          ('Oral', 'شفهي'), ('Electronic', 'إلكتروني')])
    test_date = models.DateField('تاريخ الاختبار', null=True, blank=True)
    max_score = models.DecimalField('الدرجة العظمى', max_digits=6, decimal_places=2, default=100)
    pass_score = models.DecimalField('درجة النجاح', max_digits=6, decimal_places=2, default=60)
    weight = models.DecimalField('الوزن النسبي', max_digits=5, decimal_places=2, default=100)
    max_attempts = models.PositiveSmallIntegerField('عدد المحاولات', default=1)
    counts_for_result = models.BooleanField('يحتسب في النتيجة', default=True)
    notes = models.CharField('ملاحظات', max_length=500, blank=True)

    class Meta:
        ordering = ['group', 'test_date', 'name']
        indexes = [models.Index(fields=['group', 'test_date'])]
        verbose_name = 'اختبار'
        verbose_name_plural = 'الاختبارات'

    def __str__(self) -> str:
        return self.name


class AssessmentScore(BaseModel):
    test = models.ForeignKey(AssessmentTest, on_delete=models.CASCADE, related_name='scores')
    nomination = models.ForeignKey(Nomination, null=True, blank=True, on_delete=models.SET_NULL, related_name='scores')
    employee_file_number = models.CharField('رقم الملف', max_length=30)
    employee_name = models.CharField('اسم الموظف', max_length=160)
    score = models.DecimalField('الدرجة', max_digits=6, decimal_places=2, default=0)
    attempt_no = models.PositiveSmallIntegerField('المحاولة', default=1)
    notes = models.CharField('ملاحظات', max_length=300, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['test', 'employee_file_number', 'attempt_no'], name='uq_test_employee_attempt')]
        indexes = [models.Index(fields=['employee_file_number'])]
        verbose_name = 'درجة اختبار'
        verbose_name_plural = 'درجات الاختبارات'


class TrainingResult(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='results')
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='results')
    nomination = models.ForeignKey(Nomination, null=True, blank=True, on_delete=models.SET_NULL, related_name='results')
    employee_file_number = models.CharField('رقم الملف', max_length=30)
    employee_name = models.CharField('اسم الموظف', max_length=160)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True)
    org_unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    attendance_percent = models.DecimalField('نسبة الحضور', max_digits=6, decimal_places=2, default=0)
    final_score = models.DecimalField('الدرجة النهائية', max_digits=6, decimal_places=2, default=0)
    status = models.CharField('النتيجة', max_length=20, default='PendingReview', choices=RESULT_STATUS_CHOICES)
    fail_reason = models.CharField('سبب عدم الاجتياز', max_length=500, blank=True)
    approved = models.BooleanField('معتمد', default=False)
    approved_by = models.CharField('المعتمد', max_length=150, blank=True)
    approved_at = models.DateTimeField('تاريخ الاعتماد', null=True, blank=True)
    submitted_at = models.DateTimeField('تاريخ الإرسال', null=True, blank=True)
    version = models.PositiveIntegerField('الإصدار', default=1)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['group', 'employee_file_number'], name='uq_result_group_employee')]
        indexes = [
            models.Index(fields=['event', 'approved']),
            models.Index(fields=['group', 'status']),
            models.Index(fields=['employee_file_number']),
            models.Index(fields=['event', 'approved', 'status']),
            models.Index(fields=['group', 'approved']),
        ]
        verbose_name = 'نتيجة تدريب'
        verbose_name_plural = 'نتائج التدريب'

    def __str__(self) -> str:
        return f'{self.employee_name} — {self.status}'

    @property
    def status_label(self):
        return dict(RESULT_STATUS_CHOICES).get(self.status, self.status)


def active_results(queryset=None):
    """النتائج السارية فقط: مجموعات غير ملغاة ولا ترشيح غير مؤكد لصاحبها."""
    queryset = queryset if queryset is not None else TrainingResult.objects.all()
    stale = Nomination.objects.filter(
        event_id=OuterRef('event_id'),
        employee_file_number=OuterRef('employee_file_number'),
    ).exclude(status='Confirmed')
    return queryset.exclude(group__status=Statuses.CANCELLED).filter(
        Q(nomination__isnull=True) | Q(nomination__status='Confirmed'),
    ).exclude(Exists(stale))


class Certificate(BaseModel):
    result = models.OneToOneField(TrainingResult, on_delete=models.CASCADE, related_name='certificate')
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='certificates')
    group = models.ForeignKey(EventGroup, on_delete=models.CASCADE, related_name='certificates')
    employee_file_number = models.CharField('رقم الملف', max_length=30)
    employee_name = models.CharField('اسم الموظف', max_length=160)
    program_name = models.CharField('البرنامج', max_length=200)
    event_code = models.CharField('رقم الحدث', max_length=30)
    group_name = models.CharField('المجموعة', max_length=160)
    from_date = models.DateField('من تاريخ')
    to_date = models.DateField('إلى تاريخ')
    hours = models.DecimalField('الساعات', max_digits=8, decimal_places=2, default=0)
    type = models.CharField('نوع الشهادة', max_length=20, default='Pass',
                            choices=[('Pass', 'شهادة اجتياز'), ('Attendance', 'شهادة حضور')])
    code = models.CharField('رقم الشهادة', max_length=40, unique=True)
    qr_payload = models.CharField('محتوى QR', max_length=300, blank=True)
    issued_at = models.DateTimeField('تاريخ الإصدار', auto_now_add=True)
    revoked = models.BooleanField('ملغاة', default=False)
    revoke_reason = models.CharField('سبب الإلغاء', max_length=400, blank=True)
    revoked_by = models.CharField('ألغاها', max_length=150, blank=True)
    revoked_at = models.DateTimeField('تاريخ الإلغاء', null=True, blank=True)

    class Meta:
        ordering = ['-issued_at']
        indexes = [
            models.Index(fields=['employee_file_number', 'issued_at']),
            models.Index(fields=['code']),
            models.Index(fields=['employee_file_number', 'revoked']),
        ]
        verbose_name = 'شهادة'
        verbose_name_plural = 'الشهادات'

    def __str__(self) -> str:
        return f'{self.code} — {self.employee_name}'


class EvaluationTemplate(AutoCodeModel):
    code_prefix = 'EVL'
    name = models.CharField('اسم النموذج', max_length=200)
    type = models.CharField('نوع التقييم', max_length=20, default='Program', choices=EVALUATION_TYPES)
    audience = models.CharField('الجمهور', max_length=20, default='Trainee',
                                choices=[('Trainee', 'المتدرب'), ('Manager', 'المدير المباشر')])
    available_from = models.DateField('متاح من', null=True, blank=True)
    description = models.TextField('الوصف', blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.DRAFT,
                              choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.APPROVED, 'معتمد'),
                                       (Statuses.STOPPED, 'متوقف')])
    archived = models.BooleanField('مؤرشف', default=False)
    version_no = models.PositiveIntegerField('الإصدار', default=1)
    question_groups = models.ManyToManyField('EvaluationQuestionGroup', blank=True, related_name='templates')

    class Meta:
        ordering = ['name']
        indexes = [models.Index(fields=['type', 'status'])]
        verbose_name = 'نموذج تقييم'
        verbose_name_plural = 'نماذج التقييم'

    def __str__(self) -> str:
        return self.name


class EvaluationQuestionGroup(BaseModel):
    title = models.CharField('عنوان المجموعة', max_length=200)
    sort_order = models.PositiveSmallIntegerField('الترتيب', default=0)

    class Meta:
        ordering = ['sort_order']
        verbose_name = 'مجموعة أسئلة'
        verbose_name_plural = 'مجموعات الأسئلة'

    def __str__(self) -> str:
        return self.title


class EvaluationQuestion(BaseModel):
    template = models.ForeignKey(EvaluationTemplate, on_delete=models.CASCADE, related_name='questions')
    group = models.ForeignKey(EvaluationQuestionGroup, null=True, blank=True, on_delete=models.SET_NULL, related_name='questions')
    text = models.CharField('نص السؤال', max_length=500)
    answer_type = models.CharField('نوع الإجابة', max_length=20, default='Number',
                                   choices=[('Number', 'رقمي'), ('Choice', 'اختيار'),
                                            ('YesNo', 'نعم/لا'), ('Text', 'نص حر')])
    options = models.CharField('الاختيارات', max_length=500, blank=True)
    min_value = models.DecimalField('أدنى قيمة', max_digits=6, decimal_places=2, null=True, blank=True)
    max_value = models.DecimalField('أعلى قيمة', max_digits=6, decimal_places=2, null=True, blank=True)
    sort_order = models.PositiveSmallIntegerField('الترتيب', default=0)
    archived = models.BooleanField('مؤرشف', default=False)

    class Meta:
        ordering = ['sort_order', 'id']
        indexes = [models.Index(fields=['template', 'sort_order'])]
        verbose_name = 'سؤال تقييم'
        verbose_name_plural = 'أسئلة التقييم'

    def __str__(self) -> str:
        return self.text


class EvaluationTemplateVersion(BaseModel):
    template = models.ForeignKey(EvaluationTemplate, on_delete=models.CASCADE, related_name='versions')
    version_no = models.PositiveIntegerField('الإصدار')
    issue_date = models.DateField('تاريخ الإصدار', default=date.today)
    created_by = models.CharField('أُنشئ بواسطة', max_length=150, blank=True)
    change_reason = models.CharField('سبب التعديل', max_length=400, blank=True)
    name = models.CharField('اسم النموذج', max_length=200)
    type = models.CharField('النوع', max_length=20, blank=True)
    audience = models.CharField('الجمهور', max_length=20, blank=True)
    available_from = models.DateField('متاح من', null=True, blank=True)
    description = models.TextField('الوصف', blank=True)
    status = models.CharField('الحالة', max_length=20, blank=True)
    questions_snapshot = models.JSONField('نسخة الأسئلة', default=dict, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['template', 'version_no'], name='uq_eval_template_version')]
        verbose_name = 'إصدار نموذج تقييم'
        verbose_name_plural = 'إصدارات نماذج التقييم'


class EventEvaluationLink(BaseModel):
    event = models.ForeignKey(TrainingEvent, on_delete=models.CASCADE, related_name='evaluation_links')
    template = models.ForeignKey(EvaluationTemplate, on_delete=models.CASCADE, related_name='event_links')
    template_version = models.ForeignKey(
        'EvaluationTemplateVersion', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='event_links', verbose_name='الإصدار المثبّت',
    )
    audience = models.CharField('الجمهور', max_length=20, default='Trainee')
    opens_at = models.DateTimeField('يفتح في', null=True, blank=True)
    closes_at = models.DateTimeField('يغلق في', null=True, blank=True)
    active = models.BooleanField('نشط', default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['event', 'template', 'audience'], name='uq_event_eval_link')]
        indexes = [models.Index(fields=['event', 'active'])]
        verbose_name = 'ربط تقييم بحدث'
        verbose_name_plural = 'روابط التقييم بالأحداث'


class EvaluationResponse(BaseModel):
    template = models.ForeignKey(EvaluationTemplate, on_delete=models.PROTECT, related_name='responses')
    event = models.ForeignKey(TrainingEvent, null=True, blank=True, on_delete=models.SET_NULL, related_name='evaluation_responses')
    group = models.ForeignKey(EventGroup, null=True, blank=True, on_delete=models.SET_NULL, related_name='evaluation_responses')
    responded_by = models.CharField('أجاب', max_length=150, blank=True)
    subject_file_number = models.CharField('رقم ملف الموضوع', max_length=30, blank=True)
    subject_name = models.CharField('اسم الموضوع', max_length=160, blank=True)
    source = models.CharField('مصدر الإجابة', max_length=20, default='SelfService',
                              choices=[('SelfService', 'خدمة ذاتية'), ('Paper', 'ورقية')])
    audience = models.CharField('الجمهور', max_length=20, default='Trainee',
                                choices=[('Trainee', 'المتدرب'), ('Manager', 'المدير المباشر')])
    paper_form_no = models.CharField('رقم الاستمارة الورقية', max_length=30, blank=True)
    paper_form = models.ForeignKey(
        'EvaluationPaperForm', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='responses', verbose_name='الاستمارة الورقية')
    anonymous = models.BooleanField('مجهولة', default=False)
    template_version = models.ForeignKey(
        'EvaluationTemplateVersion', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='responses', verbose_name='الإصدار المثبّت',
    )
    responded_at = models.DateTimeField('تاريخ الإجابة', auto_now_add=True)

    class Meta:
        ordering = ['-responded_at']
        indexes = [models.Index(fields=['template', 'event']), models.Index(fields=['responded_by'])]
        verbose_name = 'استجابة تقييم'
        verbose_name_plural = 'استجابات التقييم'


class EvaluationAnswer(models.Model):
    response = models.ForeignKey(EvaluationResponse, on_delete=models.CASCADE, related_name='answers')
    question = models.ForeignKey(EvaluationQuestion, on_delete=models.PROTECT, related_name='answers')
    number_value = models.DecimalField('قيمة رقمية', max_digits=8, decimal_places=2, null=True, blank=True)
    text_value = models.CharField('قيمة نصية', max_length=1000, blank=True)
    option_value = models.CharField('اختيار', max_length=200, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['response', 'question'], name='uq_eval_answer')]
        verbose_name = 'إجابة تقييم'
        verbose_name_plural = 'إجابات التقييم'


class EvaluationPaperForm(AutoCodeModel):
    """استمارة تقييم ورقية مطبوعة — باركودها (code) فريد ولا يتكرر بين دفعات الطباعة."""

    code_prefix = 'EVF'
    template_version = models.ForeignKey('EvaluationTemplateVersion', null=True, blank=True,
                                        on_delete=models.PROTECT, related_name='paper_forms',
                                        verbose_name='إصدار الاستمارة')
    link = models.ForeignKey(EventEvaluationLink, on_delete=models.CASCADE, related_name='paper_forms')
    run_no = models.PositiveIntegerField('رقم الدفعة', default=1)
    group = models.ForeignKey('EventGroup', null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='evaluation_forms', verbose_name='المجموعة')
    nomination = models.ForeignKey(Nomination, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='paper_forms')
    employee_file_number = models.CharField('رقم الملف', max_length=30, blank=True)
    employee_name = models.CharField('اسم المتدرب', max_length=160, blank=True)
    group_name = models.CharField('المجموعة', max_length=200, blank=True)
    status = models.CharField('الحالة', max_length=20, default='Printed',
                              choices=[('Printed', 'مطبوعة'), ('Used', 'مستخدمة')])
    printed_by = models.CharField('طُبعت بواسطة', max_length=150, blank=True)
    printed_at = models.DateTimeField('تاريخ الطباعة', auto_now_add=True)

    class Meta:
        ordering = ['run_no', 'id']
        indexes = [models.Index(fields=['link', 'run_no'])]
        verbose_name = 'استمارة تقييم ورقية'
        verbose_name_plural = 'استمارات التقييم الورقية'


class RewardSetting(BaseModel):
    category = models.CharField('الفئة', max_length=20, default='Trainer',
                                choices=[('Trainer', 'مدرب'), ('Coordinator', 'منسق')])
    hourly_rate = models.DecimalField('أجر الساعة', max_digits=10, decimal_places=2, default=0)
    calculation_method = models.CharField('آلية الحساب', max_length=20, default='Hourly',
        choices=[('Hourly', 'بالساعات'), ('DayTiers', 'شرائح الأيام')])
    max_amount_monthly = models.DecimalField('الحد الأقصى للمبلغ الشهري', max_digits=18, decimal_places=2, default=0)
    day_tiers = models.JSONField('شرائح الأيام', default=list, blank=True)
    active = models.BooleanField('نشط', default=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    def clean(self):
        errors = {}
        for field in ('hourly_rate', 'max_amount_monthly'):
            if getattr(self, field) is not None and getattr(self, field) < 0:
                errors[field] = 'القيمة لا يمكن أن تكون سالبة.'
        if self.calculation_method == 'Hourly' and not self.hourly_rate:
            errors['hourly_rate'] = 'أدخل أجر ساعة أكبر من صفر.'
        if self.calculation_method == 'Hourly' and not self.max_amount_monthly:
            errors['max_amount_monthly'] = 'أدخل حدًا أقصى موجبًا لمبلغ المكافأة الشهري.'
        if self.calculation_method == 'DayTiers':
            expected = 1
            try:
                if not isinstance(self.day_tiers, list) or not self.day_tiers:
                    raise ValueError
                for tier in self.day_tiers:
                    first, last = int(tier['from']), int(tier['to'])
                    rate = Decimal(str(tier['rate']))
                    if (str(first) != str(tier['from']) or str(last) != str(tier['to'])
                            or first != expected or last < first or last > 31
                            or not rate.is_finite() or rate <= 0 or rate > Decimal('99999999.99')
                            or rate.as_tuple().exponent < -2):
                        raise ValueError
                    expected = last + 1
            except (ValueError, TypeError, KeyError, InvalidOperation):
                errors['day_tiers'] = 'ابدأ باليوم 1، وأدخل شرائح متتالية بلا تداخل حتى 31 يومًا، وقيمة موجبة من منزلتين عشريتين.'
        if RewardSetting.objects.filter(category=self.category).exclude(pk=self.pk).exists():
            errors['category'] = 'يوجد إعداد لهذه الفئة بالفعل؛ عدّل الإعداد الموجود.'
        if errors:
            raise ValidationError(errors)

    class Meta:
        ordering = ['category']
        constraints = [models.UniqueConstraint(fields=['category'], name='uq_reward_setting_category')]
        indexes = [models.Index(fields=['category', 'active'])]
        verbose_name = 'إعداد استحقاق'
        verbose_name_plural = 'إعدادات الاستحقاقات'

    def __str__(self) -> str:
        return f'{self.get_category_display()} — {self.get_calculation_method_display()}'


class RewardStatement(AutoCodeModel):
    code_prefix = 'RWD'
    category = models.CharField('الفئة', max_length=20, default='Trainer',
                                choices=[('Trainer', 'مدرب'), ('Coordinator', 'منسق')])
    year = models.PositiveSmallIntegerField('السنة', default=date.today().year)
    month = models.PositiveSmallIntegerField('الشهر', default=date.today().month,
                                             validators=[MinValueValidator(1), MaxValueValidator(12)])
    status = models.CharField('الحالة', max_length=20, default=Statuses.DRAFT,
                              choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
                                       (Statuses.APPROVED, 'معتمد'), (Statuses.REJECTED, 'مرفوض')])
    total_hours = models.DecimalField('إجمالي الساعات', max_digits=10, decimal_places=2, default=0)
    total_amount = models.DecimalField('إجمالي المبلغ', max_digits=18, decimal_places=2, default=0)
    policy_snapshot = models.JSONField('إعداد الحساب المحفوظ', default=dict, blank=True)
    source_signature = models.CharField(max_length=64, blank=True)
    generated_at = models.DateTimeField('آخر احتساب', null=True, blank=True)
    created_by = models.CharField('أُنشئ بواسطة', max_length=150, blank=True)
    submitted_at = models.DateTimeField('تاريخ الإرسال', null=True, blank=True)
    submitted_by = models.CharField('أُرسل بواسطة', max_length=150, blank=True)
    approved_at = models.DateTimeField('تاريخ الاعتماد', null=True, blank=True)
    approved_by = models.CharField('المعتمد', max_length=150, blank=True)
    return_reason = models.CharField('سبب الإرجاع', max_length=500, blank=True)
    notes = models.CharField('ملاحظات', max_length=500, blank=True)

    class Meta:
        ordering = ['-year', '-month', 'category']
        constraints = [models.UniqueConstraint(fields=['category', 'year', 'month'], name='uq_reward_statement_month')]
        indexes = [models.Index(fields=['year', 'month', 'status'])]
        verbose_name = 'بيان استحقاق'
        verbose_name_plural = 'بيانات الاستحقاقات'

    def __str__(self) -> str:
        return f'{self.category} — {self.year}/{self.month:02d}'


class RewardStatementLine(BaseModel):
    statement = models.ForeignKey(RewardStatement, on_delete=models.CASCADE, related_name='lines')
    file_number = models.CharField('رقم الملف', max_length=30)
    full_name = models.CharField('الاسم', max_length=160)
    hours = models.DecimalField('الساعات', max_digits=8, decimal_places=2, default=0)
    capped_hours = models.DecimalField('الساعات المحتسبة', max_digits=8, decimal_places=2, default=0)
    hourly_rate = models.DecimalField('أجر الساعة', max_digits=10, decimal_places=2, default=0)
    amount = models.DecimalField('المبلغ', max_digits=18, decimal_places=2, default=0)
    days = models.PositiveSmallIntegerField('أيام التنفيذ', default=0)
    counted_days = models.PositiveSmallIntegerField('الأيام المحتسبة', default=0)
    calculation = models.JSONField('تفاصيل الحساب', default=dict, blank=True)
    details = models.CharField('التفاصيل', max_length=500, blank=True)

    @property
    def execution_duration(self):
        seconds = self.calculation.get('seconds')
        if seconds is None:
            return ''
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f'{hours:02}:{minutes:02}:{seconds:02}'

    class Meta:
        ordering = ['full_name']
        indexes = [models.Index(fields=['statement', 'file_number'])]
        verbose_name = 'سطر استحقاق'
        verbose_name_plural = 'سطور الاستحقاقات'


class IndividualTrainingRequest(AutoCodeModel):
    code_prefix = 'IREQ'
    employee_file_number = models.CharField('رقم الملف', max_length=30)
    employee_name = models.CharField('اسم الموظف', max_length=160)
    job_title = models.CharField('الوظيفة', max_length=160, blank=True)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True)
    org_unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    username = models.CharField('اسم المستخدم', max_length=150, blank=True)
    event = models.ForeignKey(TrainingEvent, on_delete=models.PROTECT, related_name='individual_requests')
    group = models.ForeignKey(EventGroup, null=True, blank=True, on_delete=models.PROTECT, related_name='individual_requests')
    nomination = models.ForeignKey(Nomination, null=True, blank=True, on_delete=models.SET_NULL, related_name='individual_requests')
    justification = models.TextField('مبرر الطلب', blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.SUBMITTED,
                              choices=[(Statuses.SUBMITTED, 'مقدم'), (Statuses.APPROVED, 'معتمد'),
                                       (Statuses.REJECTED, 'مرفوض'), (Statuses.CANCELLED, 'ملغي')])
    decision_by = models.CharField('البت بواسطة', max_length=150, blank=True)
    decision_at = models.DateTimeField('تاريخ البت', null=True, blank=True)
    decision_notes = models.CharField('ملاحظات البت', max_length=500, blank=True)
    sap_status = models.CharField('حالة SAP', max_length=20, default='Pending')
    sap_message = models.CharField('رسالة SAP', max_length=500, blank=True)
    sap_transferred_at = models.DateTimeField('تاريخ الترحيل', null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['employee_file_number', 'event']),
            models.Index(fields=['status', 'created_at']),
        ]
        verbose_name = 'طلب تسجيل فردي'
        verbose_name_plural = 'طلبات التسجيل الفردي'

    def __str__(self) -> str:
        return f'{self.code} — {self.employee_name}'


class ExternalTrainingRequest(AutoCodeModel):
    """طلب اعتماد تدريب فردي خاص (تدريب خارج نطاق الهيئة) في ملف الموظف."""

    code_prefix = 'XTR'
    employee_file_number = models.CharField('رقم الملف', max_length=30)
    employee_name = models.CharField('اسم الموظف', max_length=160)
    job_title = models.CharField('الوظيفة', max_length=160, blank=True)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True)
    org_unit_name = models.CharField('الوحدة', max_length=160, blank=True)
    username = models.CharField('اسم المستخدم', max_length=150, blank=True)
    course_name = models.CharField('اسم الدورة/البرنامج', max_length=200)
    provider = models.CharField('الجهة المقدّمة', max_length=200, blank=True)
    category = models.ForeignKey(
        TrainingCategory, on_delete=models.PROTECT, related_name='external_requests',
        verbose_name='التصنيف',
    )
    start_date = models.DateField('تاريخ البدء')
    end_date = models.DateField('تاريخ الانتهاء')
    duration_hours = models.DecimalField('عدد الساعات', max_digits=6, decimal_places=1, default=0)
    location = models.CharField('مكان انعقاد التدريب', max_length=200, blank=True)
    delivery_mode = models.CharField('طريقة التنفيذ', max_length=20, default=NameOf.IN_PERSON,
                                     choices=DELIVERY_MODE_CHOICES)
    result = models.CharField('نتيجة التدريب', max_length=20, default='Passed',
                              choices=[('Passed', 'اجتاز'), ('Failed', 'لم يجتز'),
                                       ('AttendanceOnly', 'حضور فقط')])
    justification = models.TextField('مبرر الطلب', blank=True)
    status = models.CharField('الحالة', max_length=20, default=Statuses.SUBMITTED,
                              choices=[(Statuses.SUBMITTED, 'مقدم'), (Statuses.APPROVED, 'معتمد'),
                                       (Statuses.REJECTED, 'مرفوض'), (Statuses.CANCELLED, 'ملغي')])
    decision_by = models.CharField('البت بواسطة', max_length=150, blank=True)
    decision_at = models.DateTimeField('تاريخ البت', null=True, blank=True)
    decision_notes = models.CharField('ملاحظات البت', max_length=500, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['employee_file_number', 'status']),
            models.Index(fields=['status', 'created_at']),
        ]
        verbose_name = 'طلب تدريب فردي خاص'
        verbose_name_plural = 'الطلبات التدريبية الفردية الخاصة'

    def __str__(self) -> str:
        return f'{self.code} — {self.course_name}'

    @property
    def status_label(self):
        return dict(self._meta.get_field('status').choices).get(self.status, self.status)


class SapTransferLog(BaseModel):
    result = models.ForeignKey(TrainingResult, null=True, blank=True, on_delete=models.SET_NULL, related_name='sap_logs')
    registration = models.ForeignKey(IndividualTrainingRequest, null=True, blank=True, on_delete=models.SET_NULL, related_name='sap_logs')
    external_training = models.ForeignKey(
        'ExternalTrainingRequest', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='sap_logs', verbose_name='التدريب الفردي المعتمد',
    )
    sap_record_id = models.CharField('معرّف سجل SAP', max_length=60, blank=True)
    source = models.CharField('المصدر', max_length=20, default='Result')
    source_id = models.PositiveIntegerField('معرّف المصدر', null=True, blank=True)
    employee_file_number = models.CharField('رقم الملف', max_length=30, blank=True)
    program_name = models.CharField('البرنامج', max_length=200, blank=True)
    direction = models.CharField('الاتجاه', max_length=20, default='Outbound')
    status = models.CharField('الحالة', max_length=20, default='Pending',
                              choices=[('Pending', 'بانتظار الإرسال'), ('Sent', 'تم الإرسال'),
                                       ('Failed', 'فشل'), ('Skipped', 'تم التجاهل')])
    payload = models.JSONField('الحمولة', default=dict, blank=True)
    error = models.CharField('الخطأ', max_length=1000, blank=True)
    attempts = models.PositiveSmallIntegerField('عدد المحاولات', default=0)
    processed_at = models.DateTimeField('تاريخ المعالجة', null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['source', 'status']),
            models.Index(fields=['employee_file_number']),
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['status', 'processed_at']),
        ]
        constraints = [models.UniqueConstraint(fields=['source', 'source_id'], name='uq_sap_transfer_source')]
        verbose_name = 'سجل ترحيل SAP'
        verbose_name_plural = 'سجلات ترحيل SAP'


class SapTransferAttempt(models.Model):
    log = models.ForeignKey(SapTransferLog, on_delete=models.CASCADE, related_name='attempts_log')
    attempt_no = models.PositiveSmallIntegerField('المحاولة')
    status = models.CharField('الحالة', max_length=20)
    error = models.CharField('الخطأ', max_length=1000, blank=True)
    http_status = models.PositiveSmallIntegerField('رمز HTTP', null=True, blank=True)
    duration_ms = models.PositiveIntegerField('المدة (مللي)', default=0)
    performed_by = models.CharField('المنفذ', max_length=150, blank=True)
    attempted_at = models.DateTimeField('تاريخ المحاولة', auto_now_add=True)

    class Meta:
        ordering = ['-attempted_at']
        constraints = [models.UniqueConstraint(fields=['log', 'attempt_no'], name='uq_sap_attempt_no')]
        indexes = [models.Index(fields=['log', 'attempt_no'])]
        verbose_name = 'محاولة ترحيل'
        verbose_name_plural = 'محاولات الترحيل'


class SapSyncLog(BaseModel):
    direction = models.CharField('الاتجاه', max_length=20, default='Inbound')
    entity = models.CharField('الكيان', max_length=40)
    entity_key = models.CharField('مفتاح السجل', max_length=60, blank=True)
    status = models.CharField('الحالة', max_length=20, default='Success',
                              choices=[('Success', 'نجح'), ('Partial', 'جزئي'), ('Failed', 'فشل')])
    received = models.PositiveIntegerField('المستلم', default=0)
    created = models.PositiveIntegerField('المضاف', default=0)
    updated = models.PositiveIntegerField('المحدث', default=0)
    skipped = models.PositiveIntegerField('المتجاهل', default=0)
    failed = models.PositiveIntegerField('الفاشل', default=0)
    message = models.CharField('الرسالة', max_length=1000, blank=True)
    triggered_by = models.CharField('بدأها', max_length=150, blank=True)
    started_at = models.DateTimeField('بدأت', auto_now_add=True)
    finished_at = models.DateTimeField('انتهت', null=True, blank=True)
    duration_ms = models.PositiveIntegerField('المدة (مللي)', default=0)

    class Meta:
        ordering = ['-started_at']
        indexes = [models.Index(fields=['entity', 'started_at']), models.Index(fields=['status', 'started_at'])]
        verbose_name = 'سجل مزامنة SAP'
        verbose_name_plural = 'سجلات مزامنة SAP'


class HallBooking(BaseModel):
    hall = models.ForeignKey(Hall, on_delete=models.PROTECT, related_name='bookings', verbose_name='القاعة')
    title = models.CharField('عنوان الحجز', max_length=200)
    booking_type = models.CharField('نوع الحجز', max_length=30, default='Training')
    start_at = models.DateTimeField('من')
    end_at = models.DateTimeField('إلى')
    expected_attendees = models.PositiveIntegerField('عدد الحضور المتوقع', default=0)
    event = models.ForeignKey(TrainingEvent, null=True, blank=True, on_delete=models.CASCADE, related_name='hall_bookings')
    group = models.ForeignKey(EventGroup, null=True, blank=True, on_delete=models.CASCADE, related_name='hall_bookings')
    status = models.CharField('الحالة', max_length=20, default=Statuses.APPROVED,
                              choices=[(Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
                                       (Statuses.APPROVED, 'معتمد'), (Statuses.CANCELLED, 'ملغى')])
    requested_by = models.CharField('مقدم الحجز', max_length=150, blank=True)
    notes = models.CharField('ملاحظات', max_length=400, blank=True)

    class Meta:
        ordering = ['-start_at']
        indexes = [
            models.Index(fields=['hall', 'start_at']),
            models.Index(fields=['start_at', 'end_at']),
            models.Index(fields=['status', 'start_at']),
        ]
        verbose_name = 'حجز قاعة'
        verbose_name_plural = 'حجوزات القاعات'

    def __str__(self) -> str:
        return f'{self.hall.name} — {self.title}'

    def overlaps(self, start, end):
        return self.start_at < end and self.end_at > start
