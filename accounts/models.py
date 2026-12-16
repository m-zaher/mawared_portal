from django.contrib.auth.models import AbstractUser
from django.db import models


class OrgUnit(models.Model):
    """الوحدة التنظيمية كما تصل من SAP، مع الحقول اللازمة للنطاق التنظيمي."""

    code = models.CharField('الكود', max_length=30, unique=True)
    name = models.CharField('الاسم', max_length=160)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    parent_code = models.CharField('كود الوحدة الأصلية', max_length=30, blank=True, db_index=True)
    path = models.CharField('المسار التنظيمي', max_length=400, blank=True, db_index=True)
    level = models.PositiveSmallIntegerField('المستوى', null=True, blank=True)
    unit_type = models.CharField('نوع الوحدة', max_length=60, blank=True)
    manager_file_number = models.CharField('رقم ملف المدير', max_length=30, blank=True)
    manager_name = models.CharField('اسم المدير', max_length=160, blank=True)
    cost_center = models.CharField('مركز التكلفة', max_length=40, blank=True)
    region = models.CharField('المنطقة', max_length=80, blank=True)
    is_active = models.BooleanField('نشطة', default=True)
    sap_synced_at = models.DateTimeField('آخر مزامنة من SAP', null=True, blank=True)

    class Meta:
        ordering = ['code']
        constraints = [
            models.UniqueConstraint(fields=['parent', 'name'], name='uq_orgunit_parent_name'),
        ]
        indexes = [
            models.Index(fields=['parent_code', 'is_active']),
            models.Index(fields=['path']),
        ]
        verbose_name = 'وحدة تنظيمية'
        verbose_name_plural = 'الوحدات التنظيمية'

    def __str__(self) -> str:
        return f'{self.code} — {self.name}'

    @property
    def descendants(self):
        if self.path:
            return OrgUnit.objects.filter(path__startswith=self.path)
        return OrgUnit.objects.filter(models.Q(pk=self.pk) | models.Q(parent=self))


class Employee(models.Model):
    """بيانات العامل الوظيفية القادمة من SAP — لا تُصان يدويًا داخل المنظومة."""

    file_number = models.CharField('رقم الملف', max_length=30, unique=True)
    full_name = models.CharField('الاسم', max_length=160)
    job_title = models.CharField('الوظيفة', max_length=160, blank=True)
    job_code = models.CharField('كود الوظيفة', max_length=30, blank=True)
    grade = models.CharField('الدرجة', max_length=80, blank=True)
    grade_code = models.CharField('كود الدرجة', max_length=30, blank=True)
    qualification = models.CharField('المؤهل', max_length=160, blank=True)
    specialization = models.CharField('التخصص', max_length=160, blank=True)
    qualification_year = models.PositiveSmallIntegerField('سنة التخرج', null=True, blank=True)
    org_unit_code = models.CharField('كود الوحدة', max_length=30, blank=True, db_index=True)
    org_unit_name = models.CharField('اسم الوحدة', max_length=160, blank=True)
    org_unit_path = models.CharField('المسار التنظيمي', max_length=400, blank=True)
    manager_file_number = models.CharField('رقم ملف المدير', max_length=30, blank=True)
    manager_name = models.CharField('اسم المدير', max_length=160, blank=True)
    manager_2nd_file_number = models.CharField('المدير الأعلى', max_length=30, blank=True)
    manager_2nd_name = models.CharField('اسم المدير الأعلى', max_length=160, blank=True)
    phone = models.CharField('الهاتف', max_length=30, blank=True)
    email = models.EmailField('البريد الإلكتروني', blank=True)
    employment_type = models.CharField('نوع التوظيف', max_length=60, blank=True)
    hire_date = models.DateField('تاريخ التعيين', null=True, blank=True)
    service_status = models.CharField('حالة الخدمة', max_length=30, default='Active', db_index=True)
    sap_synced_at = models.DateTimeField('آخر مزامنة من SAP', null=True, blank=True)

    class Meta:
        ordering = ['file_number']
        indexes = [
            models.Index(fields=['org_unit_code', 'service_status']),
            models.Index(fields=['full_name']),
            models.Index(fields=['job_title']),
        ]
        verbose_name = 'موظف'
        verbose_name_plural = 'الموظفون'

    def __str__(self) -> str:
        return f'{self.file_number} — {self.full_name}'


class Role(models.Model):
    SCOPE_GLOBAL = 'Global'
    SCOPE_ORG = 'Org'

    code = models.CharField('الكود', max_length=40, unique=True)
    name = models.CharField('الاسم', max_length=120)
    description = models.CharField('الوصف', max_length=255, blank=True)
    scope = models.CharField(
        'النطاق', max_length=10, default=SCOPE_ORG,
        choices=[(SCOPE_GLOBAL, 'عام'), (SCOPE_ORG, 'وحدة تنظيمية')],
    )
    capabilities = models.JSONField('القدرات', default=list, blank=True)
    modules = models.JSONField('الوحدات', default=list, blank=True)
    is_system = models.BooleanField('دور نظامي', default=False)
    updated_at = models.DateTimeField('آخر تحديث', auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'دور'
        verbose_name_plural = 'الأدوار'

    def __str__(self) -> str:
        return self.name

    @property
    def capability_count(self) -> int:
        return len(self.capabilities or [])


class User(AbstractUser):
    full_name = models.CharField('الاسم الكامل', max_length=160, blank=True)
    full_name_en = models.CharField('الاسم بالإنجليزية', max_length=160, blank=True)
    employee_file_number = models.CharField('الرقم الوظيفي', max_length=30, blank=True, db_index=True)
    org_unit = models.ForeignKey(
        OrgUnit, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='users', verbose_name='الوحدة التنظيمية',
    )
    include_sub_units = models.BooleanField('يشمل الوحدات التابعة', default=True)
    center_code = models.CharField('كود مركز التدريب', max_length=30, blank=True, db_index=True)
    roles = models.ManyToManyField(Role, blank=True, related_name='users', verbose_name='الأدوار')
    delegate_to = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='delegates_from', verbose_name='تفويض إلى',
    )
    last_seen_at = models.DateTimeField('آخر ظهور', null=True, blank=True)

    class Meta:
        ordering = ['username']
        indexes = [
            models.Index(fields=['org_unit', 'is_active']),
            models.Index(fields=['employee_file_number']),
        ]
        verbose_name = 'مستخدم'
        verbose_name_plural = 'المستخدمون'

    def __str__(self) -> str:
        return self.display_name

    @property
    def display_name(self) -> str:
        if self.full_name:
            return self.full_name
        return f'{self.first_name} {self.last_name}'.strip() or self.username

    @property
    def role_list(self) -> list[Role]:
        cached = getattr(self, '_role_cache', None)
        if cached is None:
            cached = list(self.roles.all())
            self._role_cache = cached
        return cached

    @property
    def role_codes(self) -> list[str]:
        return [role.code for role in self.role_list]

    @property
    def primary_role(self) -> Role | None:
        return self.role_list[0] if self.role_list else None

    @property
    def capabilities(self) -> frozenset[str]:
        cached = getattr(self, '_capability_cache', None)
        if cached is None:
            cached = frozenset(cap for role in self.role_list for cap in (role.capabilities or []))
            if self.is_superuser:
                from .permissions import ALL_CAPABILITIES
                cached = frozenset(ALL_CAPABILITIES)
            self._capability_cache = cached
        return cached

    @property
    def modules(self) -> frozenset[str]:
        cached = getattr(self, '_module_cache', None)
        if cached is None:
            cached = frozenset(module for role in self.role_list for module in (role.modules or []))
            if self.is_superuser:
                from .permissions import MODULES
                cached = frozenset(MODULES)
            self._module_cache = cached
        return cached

    @property
    def is_global(self) -> bool:
        if self.is_superuser:
            return True
        return any(role.scope == Role.SCOPE_GLOBAL for role in self.role_list)

    @property
    def initials(self) -> str:
        parts = self.display_name.split()
        return ''.join(part[:1] for part in parts[:2]) or self.username[:2].upper()

    def has_cap(self, code: str) -> bool:
        if self.is_superuser:
            return True
        if code not in self.capabilities:
            return False
        from .permissions import CAPABILITY_MODULES
        module = CAPABILITY_MODULES.get(code)
        return module is None or self.has_module(module)

    def has_module(self, module: str) -> bool:
        return self.is_superuser or module in self.modules

    def has_any(self, *codes: str) -> bool:
        return any(self.has_cap(code) for code in codes)

    def in_org_scope(self, org_code: str | None, include_children: bool = True) -> bool:
        """يفحص هل الوحدة المطلوبة داخل نطاق المستخدم التنظيمي."""
        if self.is_global:
            return True
        if not self.org_unit_id or not org_code:
            return False
        if self.org_unit.code == org_code:
            return True
        if not include_children or not self.include_sub_units:
            return False
        target = OrgUnit.objects.filter(code=org_code).only('path').first()
        if not target or not target.path or not self.org_unit.path:
            return False
        return target.path.startswith(self.org_unit.path)


class LoginAttempt(models.Model):
    username = models.CharField(max_length=150, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    successful = models.BooleanField(default=False)
    user_agent = models.CharField(max_length=300, blank=True)
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-at']
        indexes = [
            models.Index(fields=['username', 'at']),
            models.Index(fields=['ip', 'at']),
        ]
        verbose_name = 'محاولة دخول'
        verbose_name_plural = 'محاولات الدخول'
