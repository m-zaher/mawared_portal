import re
from django import forms
from django.db import models as db_models
from django.utils import timezone
from pathlib import Path

from accounts.models import Employee

from .models import (CenterEquipment, CenterEquipmentNeed, EquipmentType, Hall,
                     JobTitle, MaterialVersion, NameOf,
                     ScientificMaterial, TrainingProgram)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_UPLOAD_SUFFIXES = {'.pdf', '.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx',
                           '.png', '.jpg', '.jpeg', '.webp'}


def upload_error(upload, allowed_suffixes=None):
    """تحقق موحد من حجم ونوع ملف مرفوع مباشرة عبر request.FILES —
    يعيد رسالة خطأ عربية أو None إذا كان الملف مقبولًا."""
    if not upload:
        return None
    if upload.size > MAX_UPLOAD_BYTES:
        return 'حجم الملف يتجاوز الحد الأقصى المسموح (10 ميجابايت).'
    suffixes = allowed_suffixes or ALLOWED_UPLOAD_SUFFIXES
    if Path(upload.name).suffix.lower() not in suffixes:
        return 'نوع الملف غير مسموح.'
    return None


INPUT_CLASS = 'input'


def _apply_widget(field, model_field):
    attrs = field.widget.attrs
    attrs.setdefault('class', INPUT_CLASS)
    kind = model_field.get_internal_type()
    if isinstance(model_field, db_models.ManyToManyField):
        attrs['class'] = 'select'
        attrs.setdefault('size', 6)
    elif kind in {'ForeignKey', 'OneToOneField'}:
        attrs['class'] = 'select'
    elif kind == 'BooleanField':
        attrs['class'] = 'checkbox'
    elif kind == 'TextField':
        attrs['class'] = 'input textarea'
        attrs.setdefault('rows', 4)
    elif kind == 'DateField':
        attrs['type'] = 'date'
    elif kind == 'DateTimeField':
        attrs['type'] = 'datetime-local'
    elif kind == 'TimeField':
        attrs['type'] = 'time'
    elif kind in {'DecimalField', 'IntegerField', 'PositiveIntegerField',
                  'PositiveSmallIntegerField', 'BigIntegerField'}:
        attrs.setdefault('dir', 'ltr')
        if kind == 'DecimalField':
            attrs['step'] = '0.01'
    if kind in {'EmailField', 'URLField'}:
        attrs['dir'] = 'ltr'


def _configure_model_fields(form, *, skip=()):
    """يطبّق أدوات الواجهة على حقول النموذج المتصلة بموديل، ويتجاهل الحقول الافتراضية."""
    for name, field in form.fields.items():
        if name in skip:
            continue
        try:
            model_field = form._meta.model._meta.get_field(name)
        except Exception:
            continue
        _apply_widget(field, model_field)
        if model_field.get_internal_type() == 'FileField':
            field.widget.attrs['accept'] = '.pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx'
        if model_field.choices:
            field.widget.attrs['class'] = 'select'


def build_model_form(model, fields, *, extra_clean=None, widgets=None):
    target_model = model
    field_list = list(fields)

    class Meta:
        model = target_model
        fields = field_list

    form_class = type(f'{model.__name__}Form', (forms.ModelForm,), {'Meta': Meta, '__module__': __name__})
    original_init = form_class.__init__

    def __init__(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        _configure_model_fields(self)
        for name, attrs in (widgets or {}).items():
            if name in self.fields:
                self.fields[name].widget.attrs.update(attrs)

    form_class.__init__ = __init__

    def clean(self):
        data = super(form_class, self).clean()
        for name, upload in self.files.items():
            if not upload:
                continue
            if upload.size > MAX_UPLOAD_BYTES:
                self.add_error(name, 'حجم الملف يتجاوز الحد الأقصى المسموح (10 ميجابايت).')
                continue
            if Path(upload.name).suffix.lower() not in ALLOWED_UPLOAD_SUFFIXES:
                self.add_error(name, 'نوع الملف غير مسموح. استخدم PDF أو Word أو PowerPoint أو Excel أو صورة.')
        instance = self.instance
        if hasattr(instance, 'end_date') and hasattr(instance, 'start_date'):
            start = data.get('start_date') or getattr(instance, 'start_date', None)
            end = data.get('end_date') or getattr(instance, 'end_date', None)
            if start and end and end < start:
                self.add_error('end_date', 'تاريخ النهاية يجب أن يكون بعد تاريخ البداية.')
        if hasattr(instance, 'accreditation_expiry'):
            start = data.get('accreditation_date') or getattr(instance, 'accreditation_date', None)
            end = data.get('accreditation_expiry') or getattr(instance, 'accreditation_expiry', None)
            if start and end and end < start:
                self.add_error('accreditation_expiry', 'صلاحية الاعتماد يجب أن تكون بعد تاريخ الاعتماد.')
        if hasattr(instance, 'usable_qty') and hasattr(instance, 'total_qty'):
            total = data.get('total_qty')
            usable = data.get('usable_qty')
            if total is not None and usable is not None and usable > total:
                self.add_error('usable_qty', 'الكمية الصالحة لا تتجاوز الكمية الإجمالية.')
        if hasattr(instance, 'city') and hasattr(instance, 'governorate'):
            city = data.get('city')
            governorate = data.get('governorate')
            if city and governorate and city.governorate_id != governorate.pk:
                self.add_error('city', 'المدينة المختارة لا تتبع المحافظة المحددة.')
        if extra_clean:
            extra_clean(self, data)
        return data

    form_class.clean = clean
    return form_class


def build_employee_form(resource):
    """نموذج موظف SAP (مدرب/منسق): حقل file_number نصي يتعزّز بمنتقي SAP في الواجهة،
    وclean() يجلب الاسم والوظيفة والوحدة وبيانات الاتصال من سجل الموظف المزامَن."""
    form_class = build_model_form(resource.model, resource.form_fields)
    original_init = form_class.__init__
    original_clean = form_class.clean

    def __init__(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        field = self.fields['file_number']
        field.help_text = ('يُجلب الاسم والوظيفة والوحدة التنظيمية وبيانات الاتصال من SAP تلقائيًا — '
                           'ابحث عن الموظف بالاسم أو الرقم الوظيفي.')
        field.widget.attrs['placeholder'] = 'ابحث عن الموظف في SAP…'
        # المنسق الخارجي لا يرتبط بمراكز داخلية (سلوك Angular): حقل «المراكز»
        # يظهر فقط مع «داخلي» أو «كلاهما» ويُعطَّل ويُخفى مع «خارجي».
        if 'centers' in self.fields and 'coordination_type' in self.fields:
            self.fields['centers'].widget.attrs.update({
                'data-depends-on': 'id_coordination_type',
                'data-depends-value': f'{NameOf.INTERNAL}|{NameOf.BOTH}',
            })
        # نوع المدرب له قيمة افتراضية في الموديل — لا يُلزم في النموذج
        if 'trainer_type' in self.fields:
            self.fields['trainer_type'].required = False
            self.fields['trainer_type'].initial = getattr(self.instance, 'trainer_type', '') or 'Internal'

    def clean(self):
        data = original_clean(self)
        if 'trainer_type' in self.fields and not data.get('trainer_type'):
            self.cleaned_data['trainer_type'] = getattr(self.instance, 'trainer_type', '') or 'Internal'
        # نفس القاعدة في الباك إند: لا مراكز لمنسق خارجي (تُمسح أي قيمة مُرسلة)
        if ('coordination_type' in self.fields and 'centers' in self.fields
                and data.get('coordination_type') == NameOf.EXTERNAL):
            self.cleaned_data['centers'] = self.fields['centers'].queryset.none()
        file_number = str(
            data.get('file_number') or getattr(self.instance, 'file_number', '') or ''
        ).strip()
        employee = Employee.objects.filter(file_number=file_number).first()
        if employee is None:
            self.add_error('file_number',
                           'الموظف غير موجود في بيانات SAP. نفّذ مزامنة الموظفين أولًا.')
            return data
        self.instance.full_name = employee.full_name
        self.instance.job_title = employee.job_title
        self.instance.org_unit_code = employee.org_unit_code
        self.instance.org_unit_name = employee.org_unit_name
        self.instance.phone = employee.phone
        self.instance.email = employee.email
        self.instance.sap_synced_at = timezone.now()
        return data

    form_class.__init__ = __init__
    form_class.clean = clean
    return form_class


def build_resource_form(resource):
    if resource.employee_source:
        return build_employee_form(resource)
    if resource.slug == 'materials':
        return build_material_form(resource)
    if resource.slug == 'programs':
        return build_program_form(resource)
    return build_model_form(resource.model, resource.form_fields)


def selected_category_id(form) -> int | None:
    """معرّف التصنيف المختار/الحالي في نموذج — من البيانات المُرسلة أو المثيل."""
    if form.is_bound:
        raw = (form.data.get('category') or '').strip()
    else:
        raw = form.instance.category_id or form.initial.get('category')
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def scoped_materials(category_id):
    """المواد النشطة المتاحة لبرنامج التصنيف المحدد: نفس التصنيف أو غير المصنّفة."""
    queryset = ScientificMaterial.objects.filter(is_active=True)
    if category_id:
        queryset = queryset.filter(
            db_models.Q(category_id=category_id) | db_models.Q(category__isnull=True))
    return queryset


class EmployeeFileNumbersField(forms.Field):
    """موظفون متعددون — يُرسل أرقام ملفات مفصولة بفواصل عبر حقل نصي مُخفى
    يعززه منتقي SAP متعدد في الواجهة، ويعيد queryset الموظفين المطابقين."""

    def __init__(self, **kwargs):
        kwargs.setdefault('widget', forms.TextInput(attrs={
            'data-person-multi': '1',
            'class': 'pp-file',
            'autocomplete': 'off',
        }))
        kwargs['required'] = False
        super().__init__(**kwargs)

    def clean(self, value):
        files = list(dict.fromkeys(
            part.strip() for part in (value or '').split(',') if part.strip()))
        if not files:
            return Employee.objects.none()
        employees = Employee.objects.filter(file_number__in=files)
        found = {emp.file_number for emp in employees}
        unknown = [num for num in files if num not in found]
        if unknown:
            raise forms.ValidationError(
                'أرقام ملفات غير موجودة في بيانات SAP: ' + '، '.join(unknown[:5]))
        return employees


class _CategoryTagMixin:
    """يُوسم كل option بـ data-category حتى يفلتره الفرونت إند حسب التصنيف."""

    category_map = {}

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index,
                                       subindex=subindex, attrs=attrs)
        cat = self.category_map.get(str(value))
        if cat:
            option['attrs']['data-category'] = cat
        return option


class CategoryOptionsSelect(_CategoryTagMixin, forms.SelectMultiple):
    """قائمة متعددة تُوسم كل خيار بـ data-category حتى يفلترها الفرونت إند
    حسب التصنيف المختار في نفس النموذج."""


class CategoryOptionSelect(_CategoryTagMixin, forms.Select):
    """قائمة اختيار واحد بنفس وسم data-category للفلترة المتتالية."""


def build_material_form(resource):
    """نموذج المادة العلمية: «مالكو المحتوى» اختيار متعدد من SAP عبر منتقي
    مخصص (بدل قائمة منسدلة بمئات آلاف الخيارات التي كانت تُبطئ تحميل النموذج)،
    و«مراجع المحتوى» حقل file_number يتعززه بطاقة المنتقي ويُتحقق منه في الباك إند.
    قائمة «البرامج المرتبطة» تُفلتر حسب التصنيف المختار."""
    form_class = build_model_form(resource.model, resource.form_fields)
    original_init = form_class.__init__
    original_clean = form_class.clean

    def __init__(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        _scope_programs(self)
        csv = (','.join(owner.file_number for owner in self.instance.content_owners.all())
               if self.instance.pk else '')
        self.fields['content_owners'] = EmployeeFileNumbersField(initial=csv)
        self.fields['content_owners'].label = 'مالكو المحتوى'
        self.fields['content_owners'].help_text = (
            'اختر موظفي SAP الذين يملكون محتوى المادة — يمكن اختيار أكثر من شخص.')
        reviewer = self.fields['content_owner_file_number']
        reviewer.label = 'مراجع المحتوى'
        reviewer.help_text = ('يُجلب الاسم تلقائيًا من SAP — ابحث عن المراجع '
                              'بالاسم أو الرقم الوظيفي.')
        reviewer.widget.attrs['placeholder'] = 'ابحث عن المراجع في SAP…'
        self.fields['content_owner_name'].label = 'اسم المراجع'
        latest = (self.instance.versions.order_by('-issue_date', '-id').first()
                  if self.instance.pk else None)
        is_edit = bool(self.instance.pk)
        self.fields['version_file'] = forms.FileField(
            required=False,
            label='استبدال ملف الإصدار' if is_edit else 'ملف المادة',
            widget=forms.ClearableFileInput(attrs={'class': 'input'}),
            help_text=('عند رفع ملف جديد يجب استكمال بيانات الإصدار — '
                       'يُحدَّث المسودة الحالية أو يُنشأ إصدار جديد.' if is_edit
                       else 'يُسجَّل تلقائيًا كإصدار أول (مسودة) عند الحفظ.'))
        if is_edit:
            self.fields['version_no'] = forms.CharField(
                max_length=30, required=False, label='رقم الإصدار',
                initial=latest.version_no if latest else '',
                widget=forms.TextInput(attrs={'class': 'input'}))
            self.fields['version_issue_date'] = forms.DateField(
                required=False, label='تاريخ الإصدار',
                initial=latest.issue_date if latest else None,
                widget=forms.DateInput(attrs={'type': 'date', 'class': 'input'}))
        self.fields['version_note'] = forms.CharField(
            required=False,
            label='وصف التحديث' if is_edit else 'وصف الإصدار',
            initial=(latest.update_description if latest else ''),
            widget=forms.Textarea(attrs={'class': 'input', 'rows': 2}))
        order = ['name', 'category', 'content_owners', 'content_owner_file_number',
                 'content_owner_name', 'is_active', 'description', 'version_file',
                 'version_no', 'version_issue_date', 'version_note', 'programs']
        self.fields = {key: self.fields[key] for key in order if key in self.fields}

    def _selected_category_id(self):
        return selected_category_id(self)

    def _scope_programs(self):
        """يبقي برامج التصنيف المختار + البرامج غير المصنفة، ويضمّن برامج
        المادة الحالية عند التعديل حتى لا تُرفض اختيارات سابقة قديمة."""
        field = self.fields.get('programs')
        if field is None:
            return
        category_id = _selected_category_id(self)
        queryset = TrainingProgram.objects.all()
        if category_id:
            queryset = queryset.filter(
                db_models.Q(category_id=category_id) | db_models.Q(category__isnull=True))
        if self.instance.pk:
            queryset = queryset | self.instance.programs.all()
        field.queryset = queryset.distinct()
        widget = CategoryOptionsSelect(attrs=dict(field.widget.attrs))
        widget.choices = field.choices
        widget.category_map = {str(p.pk): p.category_id for p in field.queryset}
        widget.attrs['data-filter-source'] = 'id_category'
        field.widget = widget

    def clean(self):
        data = original_clean(self)
        file_number = str(data.get('content_owner_file_number') or '').strip()
        if file_number:
            employee = Employee.objects.filter(file_number=file_number).first()
            if employee is None:
                self.add_error('content_owner_file_number',
                               'المراجع غير موجود في بيانات SAP. نفّذ مزامنة الموظفين أولًا.')
            else:
                # الاسم من سجل SAP هو المصدر — لا يُعتمد على ما أرسلته الواجهة
                data['content_owner_name'] = employee.full_name
        elif self.instance.pk:
            data['content_owner_name'] = ''
        if self.instance.pk and data.get('version_file'):
            for name, label in (('version_no', 'رقم الإصدار'),
                                ('version_issue_date', 'تاريخ الإصدار'),
                                ('version_note', 'وصف التحديث')):
                if not data.get(name):
                    self.add_error(name, f'{label} مطلوب عند استبدال ملف الإصدار.')
        return data

    form_class.__init__ = __init__
    form_class.clean = clean
    return form_class


def _current_material_versions(materials):
    """أحدث إصدار لكل مادة — نفس ترتيب خاصية current_version (تاريخ الإصدار ثم الأعلى)."""
    rows = (MaterialVersion.objects.filter(material__in=materials)
            .order_by('material_id', '-issue_date', '-id')
            .values_list('id', 'material_id'))
    seen, ids = set(), []
    for version_id, material_id in rows:
        if material_id not in seen:
            seen.add(material_id)
            ids.append(version_id)
    return MaterialVersion.objects.filter(pk__in=ids)


def build_program_form(resource):
    """نموذج البرنامج: «المواد العلمية» تُفلتر حسب التصنيف المختار —
    عند الإنشاء يظهر الإصدار الحالي لكل مادة فقط، وعند التعديل كل الإصدارات
    للمواد المؤهلة مع الحفاظ على الإصدارات المرتبطة حاليًا."""
    def validate_criteria(form, data):
        method = data.get('pass_method')
        if method in {'Exam', 'Practical', 'AttendanceAndExam'}:
            score = data.get('pass_score')
            if score is None or not 0 <= score <= 100:
                form.add_error('pass_score', 'حدد درجة النجاح كنسبة من صفر إلى 100.')
        if method in {'Attendance', 'AttendanceAndExam'} and data.get('min_attendance_percent') is None:
            data['min_attendance_percent'] = 80

    form_class = build_model_form(
        resource.model, resource.form_fields, extra_clean=validate_criteria,
        widgets={'description': {'rows': 2}, 'objectives': {'rows': 2}})
    original_init = form_class.__init__

    def __init__(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        for name, modes in [('pass_score', 'Exam|AttendanceAndExam|Practical'),
                            ('min_attendance_percent', 'Attendance|AttendanceAndExam')]:
            self.fields[name].widget.attrs.update({
                'data-depends-on': self['pass_method'].auto_id,
                'data-depends-value': modes, 'min': 0, 'max': 100,
            })
        self.fields['pass_score'].label = 'درجة النجاح %'
        self.fields['pass_score'].help_text = 'مطلوبة للاختبار والتقييم العملي فقط.'
        self.fields['min_attendance_percent'].help_text = 'الافتراضي 80% عند اشتراط الحضور.'
        field = self.fields.get('material_versions')
        if field is None:
            return
        category_id = selected_category_id(self)
        materials = scoped_materials(category_id)
        if self.instance.pk:
            queryset = MaterialVersion.objects.filter(
                db_models.Q(material__in=materials)
                | db_models.Q(pk__in=self.instance.material_versions.values('pk')))
        else:
            queryset = _current_material_versions(materials)
        field.queryset = queryset.select_related('material').order_by(
            'material__name', '-issue_date', '-id')
        field.label = 'المواد العلمية'
        field.help_text = ('يظهر الإصدار الحالي لكل مادة من نفس التصنيف أو غير المصنّفة.'
                           if not self.instance.pk else
                           'كل إصدارات المواد المؤهلة متاحة — الإصدارات المرتبطة حاليًا تبقى محددة.')
        widget = CategoryOptionsSelect(attrs=dict(field.widget.attrs))
        widget.choices = field.choices
        widget.category_map = {
            str(version.pk): version.material.category_id
            for version in field.queryset
        }
        widget.attrs['data-filter-source'] = 'id_category'
        field.widget = widget

    form_class.__init__ = __init__
    return form_class


def material_program_options(material):
    """البرامج المؤهلة للربط بمادة: نفس التصنيف أو غير المصنّفة، وغير المرتبطة
    (عبر علاقة programs أو تثبيت أحد إصدارات المادة في البرنامج)."""
    queryset = TrainingProgram.objects.all()
    if material.category_id:
        queryset = queryset.filter(
            db_models.Q(category_id=material.category_id) | db_models.Q(category__isnull=True))
    return queryset.exclude(
        db_models.Q(pk__in=material.programs.values('pk'))
        | db_models.Q(material_versions__material=material)
    ).distinct().order_by('name')


class MaterialProgramLinkForm(forms.Form):
    """اختيار برامج متعددة لربطها بمادة — يُعرض في نافذة من صفحة تفاصيلها."""

    programs = forms.ModelMultipleChoiceField(
        queryset=TrainingProgram.objects.none(), label='البرامج التدريبية',
        widget=forms.SelectMultiple(attrs={'class': 'select', 'size': 8}),
        help_text='تظهر البرامج غير المرتبطة من نفس تصنيف المادة أو غير المصنّفة.')

    def __init__(self, *args, material=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.material = material
        if material is not None:
            self.fields['programs'].queryset = material_program_options(material)

    def clean_programs(self):
        programs = self.cleaned_data['programs']
        material = self.material
        if material is not None and material.category_id:
            if any(p.category_id not in (material.category_id, None) for p in programs):
                raise forms.ValidationError('لا يمكن ربط برامج من تصنيف مختلف عن تصنيف المادة.')
        return programs


def program_material_options(program):
    """إصدارات المواد المؤهلة للربط ببرنامج: مواد نشطة من نفس تصنيف البرنامج
    أو غير المصنّفة، وغير مرتبطة به (تثبيت إصدار أو ربط مادة مباشر)."""
    return (MaterialVersion.objects
            .filter(material__in=scoped_materials(program.category_id))
            .exclude(
                db_models.Q(material_id__in=program.materials.values('pk'))
                | db_models.Q(material_id__in=program.material_versions.values('material_id')))
            .select_related('material')
            .order_by('material__name', '-issue_date', '-id'))


class ProgramJobLinkForm(forms.Form):
    """اختيار مسميات وظيفية متعددة لربطها ببرنامج — نافذة من صفحة تفاصيله."""

    jobs = forms.ModelMultipleChoiceField(
        queryset=JobTitle.objects.none(), label='الوظائف المستهدفة',
        widget=forms.SelectMultiple(attrs={'class': 'select', 'size': 8}),
        help_text='تظهر المسميات الوظيفية النشطة غير المرتبطة بالبرنامج حاليًا.')

    def __init__(self, *args, program=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.program = program
        if program is not None:
            self.fields['jobs'].queryset = (
                JobTitle.objects.filter(is_active=True)
                .exclude(pk__in=program.target_jobs.values('pk'))
                .order_by('name'))


class ProgramMaterialLinkForm(forms.Form):
    """اختيار إصدارات مواد متعددة لتثبيتها في برنامج — نافذة من صفحة تفاصيله."""

    versions = forms.ModelMultipleChoiceField(
        queryset=MaterialVersion.objects.none(), label='المواد العلمية',
        widget=forms.SelectMultiple(attrs={'class': 'select', 'size': 8}),
        help_text='تظهر إصدارات المواد المؤهلة من نفس تصنيف البرنامج أو غير المصنّفة.')

    def __init__(self, *args, program=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.program = program
        if program is not None:
            self.fields['versions'].queryset = program_material_options(program)


CENTER_DAY_CHOICES = [
    ('Sun', 'الأحد'), ('Mon', 'الاثنين'), ('Tue', 'الثلاثاء'),
    ('Wed', 'الأربعاء'), ('Thu', 'الخميس'), ('Fri', 'الجمعة'), ('Sat', 'السبت'),
]
_DAY_ORDER = {code: index for index, (code, _label) in enumerate(CENTER_DAY_CHOICES)}
_AR_DAY_TO_CODE = {label: code for code, label in CENTER_DAY_CHOICES}


def _parse_center_days(raw: str) -> list[str]:
    """يقرأ أيام العمل من أي صيغة قديمة: أكواد (Sun,Mon)، أسماء عربية، فواصل مختلفة،
    أو نطاق مثل «الأحد — الخميس» الذي يعني كل الأيام من الأحد حتى الخميس."""
    ordered = []
    for part in re.split(r'[,،]|\s+[—–-]\s+', raw or ''):
        token = part.strip()
        if not token:
            continue
        code = _AR_DAY_TO_CODE.get(token, token)
        if code in _DAY_ORDER and code not in ordered:
            ordered.append(code)
    # نطاق بصيغتين فقط مفصولتين بشرطة (وليس بفاصلة) → توسعة شاملة
    if (len(ordered) == 2 and ',' not in (raw or '') and '،' not in (raw or '')
            and re.search(r'\s+[—–-]\s+', raw or '')):
        start, end = (_DAY_ORDER[code] for code in ordered)
        span = list(range(start, end + 1)) if start <= end else \
            list(range(start, 7)) + list(range(0, end + 1))
        ordered = [CENTER_DAY_CHOICES[i][0] for i in span]
    return sorted(ordered, key=_DAY_ORDER.get)


def _parse_center_hours(raw: str) -> tuple[str, str]:
    """يقرأ «من/إلى» من صيغ مثل '8:00 - 16:00' أو '8:00 — 16:00'."""
    parts = [p.strip() for p in re.split(r'\s*[—–]\s*|\s+-\s+', raw or '') if p.strip()]
    if len(parts) < 2:
        return '', ''

    def norm(token: str) -> str:
        match = re.match(r'(\d{1,2}):(\d{2})', token)
        return f'{int(match.group(1)):02d}:{match.group(2)}' if match else ''

    return norm(parts[0]), norm(parts[1])


class CitySelect(forms.Select):
    """خيار المدينة يحمل معرّف محافظتها (data-gov) لتصفية القائمة المنسدلة."""

    gov_map = {}

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index,
                                       subindex=subindex, attrs=attrs)
        gov = self.gov_map.get(str(value)) if value else None
        if gov is not None:
            option.setdefault('attrs', {})['data-gov'] = str(gov)
        return option


class TrainingCenterForm(forms.ModelForm):
    """نموذج المركز: مدينة تابعة للمحافظة، أيام عمل كقائمة، وساعات من/إلى."""

    working_days = forms.MultipleChoiceField(
        label='أيام العمل', choices=CENTER_DAY_CHOICES, required=False,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'day-checks'}),
        help_text='حدد أيام العمل الفعلية للمركز.',
    )
    wh_from = forms.TimeField(
        label='ساعات العمل (من)', required=False,
        widget=forms.TimeInput(attrs={'class': INPUT_CLASS, 'type': 'time'}))
    wh_to = forms.TimeField(
        label='ساعات العمل (إلى)', required=False,
        widget=forms.TimeInput(attrs={'class': INPUT_CLASS, 'type': 'time'}))
    working_hours = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        from .models import TrainingCenter
        model = TrainingCenter
        fields = ['name', 'governorate', 'city', 'address', 'location_url',
                  'manager_file_number', 'manager_name',
                  'alternate_manager_file_number', 'alternate_manager_name',
                  'phone', 'email', 'working_days', 'wh_from', 'wh_to',
                  'working_hours', 'status']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_model_fields(
            self, skip={'working_days', 'wh_from', 'wh_to', 'working_hours'})
        from core.models import City
        widget = CitySelect(attrs={'class': 'select', 'data-filter-source': 'id_governorate',
                                   'data-filter-attr': 'gov'})
        widget.gov_map = {
            str(city.pk): city.governorate_id
            for city in City.objects.only('pk', 'governorate_id')
        }
        self.fields['city'].widget = widget
        widget.choices = self.fields['city'].choices
        # الحقول النصية الطويلة والأيام تاخذ عرض الصف كاملًا
        for name in ('name', 'address', 'location_url'):
            self.fields[name].widget.attrs['class'] = 'input wf-full'
        self.fields['working_days'].widget.attrs['class'] = 'day-checks wf-full'
        self.fields['status'].widget.attrs['class'] = 'select wf-full'
        if self.instance.pk:
            days = _parse_center_days(self.instance.working_days)
            self.fields['working_days'].initial = days
            self.initial['working_days'] = days
            frm, to = _parse_center_hours(self.instance.working_hours)
            self.fields['wh_from'].initial = frm
            self.fields['wh_to'].initial = to

    def clean(self):
        data = super().clean()
        frm, to = data.get('wh_from'), data.get('wh_to')
        if frm and to:
            if frm >= to:
                self.add_error('wh_to', 'ساعة النهاية يجب أن تكون بعد ساعة البداية.')
            else:
                data['working_hours'] = f'{frm:%H:%M} - {to:%H:%M}'
        elif frm or to:
            self.add_error('wh_to', 'أدخل ساعتي البداية والنهاية معًا.')
            data['working_hours'] = ''
        else:
            data['working_hours'] = ''
        days = [d for d in (data.get('working_days') or []) if d in _DAY_ORDER]
        days.sort(key=_DAY_ORDER.get)
        data['working_days'] = ','.join(days)
        return data


class HallOptionSelect(forms.Select):
    """خيارات القاعات تحمل معرّف مركزها (data-center) لتصفية متتالية مع حقل المركز."""

    center_map = {}

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index,
                                       subindex=subindex, attrs=attrs)
        center_id = self.center_map.get(str(value)) if value else None
        if center_id is not None:
            option.setdefault('attrs', {})['data-center'] = str(center_id)
        return option


class CenterEquipmentForm(forms.ModelForm):
    """تجهيزات المراكز — نفس منطق Angular: القاعة تتبع المركز وتظهر فقط مع «داخل قاعة»."""

    class Meta:
        model = CenterEquipment
        fields = ['center', 'equipment_type', 'placement_type', 'hall',
                  'total_qty', 'usable_qty', 'mobility_type', 'status']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_model_fields(self)
        # عند تثبيت المركز (fix_center من صفحة المركز) تُحصر القاعات في نفس المركز
        locked_center = self.initial.get('center')
        if locked_center:
            try:
                self.fields['hall'].queryset = Hall.objects.filter(center_id=int(locked_center))
            except (TypeError, ValueError):
                pass
        widget = HallOptionSelect(attrs={
            'class': 'select',
            'data-filter-source': 'id_center',
            'data-filter-attr': 'center',
            'data-depends-on': 'id_placement_type',
            'data-depends-value': NameOf.HALL,
        })
        widget.center_map = {
            str(hall.pk): hall.center_id for hall in Hall.objects.only('pk', 'center_id')
        }
        self.fields['hall'].widget = widget
        widget.choices = self.fields['hall'].choices
        self.fields['hall'].required = False

    def clean(self):
        data = super().clean()
        center = data.get('center')
        hall = data.get('hall')
        equipment_type = data.get('equipment_type')
        placement = data.get('placement_type')
        total = data.get('total_qty')
        usable = data.get('usable_qty')
        if total is not None and usable is not None and usable > total:
            self.add_error('usable_qty', 'الكمية الصالحة لا يمكن أن تتجاوز الكمية الإجمالية.')
        # نفس منطق الخادم الأصلي: القاعة تُصفَّر إلا مع «داخل قاعة»، وتُطلب معه
        if placement != NameOf.HALL:
            data['hall'] = hall = None
        elif placement == NameOf.HALL and hall is None:
            self.add_error('hall', 'يجب تحديد القاعة عند اختيار مكان التجهيز داخل قاعة.')
        if hall and center and hall.center_id != center.pk:
            self.add_error('hall', 'القاعة المختارة لا تتبع المركز المحدد.')
        # منع تكرار نفس نوع التجهيز لنفس الموقع — يُعدَّل السجل الموجود بدل إضافة جديد
        if center and equipment_type and (placement != NameOf.HALL or hall is not None):
            duplicate = CenterEquipment.objects.filter(
                center=center, equipment_type=equipment_type, hall=hall)
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                self.add_error(
                    None,
                    'تم تسجيل نفس نوع التجهيز لنفس الموقع مسبقًا؛ عدّل الكمية بدلاً من إضافة سجل جديد.')
        return data


class CenterEquipmentNeedForm(forms.ModelForm):
    """تسجيل احتياج تجهيز لمركز — القاعة اختيارية وتُحصر في قاعات نفس المركز."""

    class Meta:
        model = CenterEquipmentNeed
        fields = ['equipment_type', 'hall', 'requested_qty', 'notes']
        labels = {'requested_qty': 'الكمية المطلوب توفيرها'}

    def __init__(self, *args, center=None, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_model_fields(self)
        self.center = center
        self.fields['equipment_type'].queryset = EquipmentType.objects.filter(is_active=True)
        self.fields['hall'].queryset = (Hall.objects.filter(center=center)
                                        if center is not None else Hall.objects.none())
        self.fields['hall'].required = False
        self.fields['requested_qty'].min_value = 1
        self.fields['requested_qty'].widget.attrs['min'] = 1

    def clean(self):
        data = super().clean()
        hall = data.get('hall')
        if hall is not None and self.center is not None and hall.center_id != self.center.pk:
            self.add_error('hall', 'القاعة المختارة لا تتبع المركز المحدد.')
        requested = data.get('requested_qty')
        if requested is not None and requested < 1:
            self.add_error('requested_qty', 'الكمية المطلوبة يجب أن تكون 1 على الأقل.')
        return data


class CenterEquipmentNeedFulfillForm(forms.Form):
    """تسجيل كمية موفَّرة من احتياج — تتحقق ألا تتجاوز الكمية المتبقية."""

    qty = forms.IntegerField(label='الكمية الموفَّرة', min_value=1)

    def __init__(self, *args, need=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.need = need
        self.fields['qty'].widget.attrs.update({'min': 1, 'dir': 'ltr', 'class': 'input'})
        if need is not None:
            self.fields['qty'].max_value = need.remaining_qty
            self.fields['qty'].widget.attrs['max'] = need.remaining_qty

    def clean_qty(self):
        qty = self.cleaned_data['qty']
        if self.need is not None and qty > self.need.remaining_qty:
            raise forms.ValidationError(
                f'الكمية تتجاوز المتبقي من الاحتياج ({self.need.remaining_qty}).')
        return qty
