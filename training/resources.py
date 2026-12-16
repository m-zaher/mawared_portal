"""سجل موحّد لشاشات البيانات الأساسية في موديول التدريب.

كل شاشة قائمة/إضافة/تعديل تُعرّف هنا مرة واحدة (الأعمدة، الفلاتر، حقول النموذج،
الصلاحية)، وتتولى العروض العامة تنفيذ السلوك نفسه في كل الشاشات.
"""

from dataclasses import dataclass, field

from accounts.permissions import Caps
from core.table import Column

from .models import (
    CenterEquipment, Coordinator, EquipmentType, ExternalEntity, ExternalEntityType, Hall,
    ScientificMaterial, Trainer, TrainingCategory, TrainingCenter,
    TrainingProgram,
)


@dataclass(frozen=True)
class DetailField:
    label: str
    attr: str
    kind: str = 'text'  # text | date | datetime | bool | status


@dataclass(frozen=True)
class Resource:
    slug: str
    model: type
    title: str
    singular: str
    icon: str
    description: str
    columns: list[Column]
    form_fields: list[str]
    search_fields: list[str] = field(default_factory=list)
    select_related: tuple = ()
    prefetch_related: tuple = ()
    order_by: tuple = ('-id',)
    write_capability: str = Caps.TRAINING_MASTERS
    detail_fields: list[DetailField] = field(default_factory=list)
    detail_enabled: bool = True
    employee_source: bool = False

    def queryset(self):
        queryset = self.model.objects.all()
        if self.select_related:
            queryset = queryset.select_related(*self.select_related)
        if self.prefetch_related:
            queryset = queryset.prefetch_related(*self.prefetch_related)
        return queryset.order_by(*self.order_by)


def _status(value):
    return value.get_status_display() if hasattr(value, 'get_status_display') else value


RESOURCES = {
    'categories': Resource(
        slug='categories', model=TrainingCategory, title='تصنيفات التدريب', singular='تصنيف',
        icon='layers', description='التصنيفات الرئيسية والفرعية للبرامج والمواد العلمية.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'التصنيف', sort_field='name'),
            Column('parent', 'التصنيف الرئيسي', filter='select', filter_field='parent_id', cast='int',
                   sort_field='parent__name', export=lambda o: o.parent.name if o.parent else '—'),
            Column('description', 'الوصف', filter='none'),
            Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
                   options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'غير نشط'}],
                   export=lambda o: 'نشط' if o.is_active else 'غير نشط'),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['name', 'parent', 'description', 'is_active'],
        search_fields=['code', 'name', 'description'],
        select_related=('parent',), order_by=('name',),
        detail_fields=[DetailField('الكود', 'code'), DetailField('التصنيف', 'name'),
                       DetailField('التصنيف الرئيسي', 'parent'), DetailField('الوصف', 'description'),
                       DetailField('الحالة', 'is_active', 'bool')],
    ),
    'centers': Resource(
        slug='centers', model=TrainingCenter, title='مراكز التدريب', singular='مركز',
        icon='building', description='مراكز التدريب الداخلية وبياناتها الجغرافية ومسئولوها.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'المركز', sort_field='name'),
            Column('governorate', 'المحافظة', filter='select', filter_field='governorate_id', cast='int',
                   sort_field='governorate__name', export=lambda o: o.governorate.name if o.governorate else '—'),
            Column('manager_name', 'المسئول', sort_field='manager_name'),
            Column('phone', 'الهاتف', filter='none', align='end'),
            Column('status', 'الحالة', filter='select', sort_field='status',
                   export=lambda o: _status(o)),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['name', 'governorate', 'city',
                     'address', 'location_url', 'manager_file_number', 'manager_name',
                     'alternate_manager_file_number', 'alternate_manager_name', 'phone', 'email',
                     'working_days', 'working_hours', 'status'],
        search_fields=['code', 'name', 'address', 'manager_name', 'phone'],
        select_related=('governorate', 'city'), prefetch_related=('halls', 'equipment__equipment_type'),
        order_by=('name',),
        detail_fields=[DetailField('الكود', 'code'), DetailField('المركز', 'name'),
                       DetailField('المحافظة', 'governorate'), DetailField('المدينة', 'city'),
                       DetailField('العنوان', 'address'), DetailField('المسئول', 'manager_name'),
                       DetailField('الهاتف', 'phone'), DetailField('البريد', 'email'),
                       DetailField('الحالة', 'status')],
    ),
    'halls': Resource(
        slug='halls', model=Hall, title='القاعات التدريبية', singular='قاعة',
        icon='door', description='قاعات مراكز التدريب وسعاتها وحالتها.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'القاعة', sort_field='name'),
            Column('center', 'المركز', filter='select', filter_field='center_id', cast='int',
                   sort_field='center__name', export=lambda o: o.center.name),
            Column('hall_type', 'النوع', filter='select', sort_field='hall_type', export=lambda o: o.get_hall_type_display()),
            Column('capacity', 'السعة', filter='none', align='end', sort_field='capacity'),
            Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: _status(o)),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['center', 'name', 'location_inside', 'hall_type', 'capacity',
                     'accessible_for_disabled', 'description', 'status'],
        search_fields=['code', 'name', 'center__name', 'description'],
        select_related=('center',), order_by=('center__name', 'name'),
        detail_fields=[DetailField('الكود', 'code'), DetailField('القاعة', 'name'),
                       DetailField('المركز', 'center'), DetailField('النوع', 'hall_type'),
                       DetailField('السعة', 'capacity'), DetailField('الحالة', 'status')],
    ),
    'equipment-types': Resource(
        slug='equipment-types', model=EquipmentType, title='أنواع التجهيزات', singular='نوع تجهيز',
        icon='monitor', description='قائمة موحدة لأسماء التجهيزات ووحدات قياسها.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'التجهيز', sort_field='name'),
            Column('unit', 'وحدة القياس', filter='select', sort_field='unit', export=lambda o: o.get_unit_display()),
            Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
                   options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'غير نشط'}],
                   export=lambda o: 'نشط' if o.is_active else 'غير نشط'),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['name', 'unit', 'is_active'],
        search_fields=['code', 'name'], order_by=('name',),
        detail_fields=[DetailField('الكود', 'code'), DetailField('التجهيز', 'name'),
                       DetailField('وحدة القياس', 'unit'), DetailField('الحالة', 'is_active', 'bool')],
    ),
    'entity-types': Resource(
        slug='entity-types', model=ExternalEntityType, title='أنواع جهات التدريب الخارجية',
        singular='نوع جهة', icon='briefcase',
        description='قائمة موحدة لأنواع جهات التدريب الخارجية المتاحة في النماذج والفلاتر.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'النوع', sort_field='name'),
            Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
                   options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'غير نشط'}],
                   export=lambda o: 'نشط' if o.is_active else 'غير نشط'),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['name', 'is_active'],
        search_fields=['code', 'name'], order_by=('name',),
        detail_fields=[DetailField('الكود', 'code'), DetailField('النوع', 'name'),
                       DetailField('الحالة', 'is_active', 'bool')],
    ),
    'equipment': Resource(
        slug='equipment', model=CenterEquipment, title='تجهيزات المراكز', singular='تجهيز مركز',
        icon='monitor', description='الكميات الفعلية من التجهيزات داخل كل مركز أو قاعة.',
        columns=[
            Column('center', 'المركز', filter='select', filter_field='center_id', cast='int',
                   sort_field='center__name', export=lambda o: o.center.name),
            Column('equipment_type', 'التجهيز', filter='select', filter_field='equipment_type_id', cast='int',
                   sort_field='equipment_type__name', export=lambda o: o.equipment_type.name),
            Column('hall', 'القاعة', filter='select', filter_field='hall_id', cast='int',
                   sort_field='hall__name', export=lambda o: o.hall.name if o.hall else 'مشترك بالمركز'),
            Column('total_qty', 'الإجمالي', filter='none', align='end', sort_field='total_qty'),
            Column('usable_qty', 'الصالح', filter='none', align='end', sort_field='usable_qty'),
            Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: _status(o)),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['center', 'equipment_type', 'placement_type', 'hall', 'total_qty', 'usable_qty',
                     'mobility_type', 'status'],
        search_fields=['center__name', 'equipment_type__name'],
        select_related=('center', 'equipment_type', 'hall'), order_by=('center__name', 'equipment_type__name'),
        detail_fields=[DetailField('المركز', 'center'), DetailField('التجهيز', 'equipment_type'),
                       DetailField('القاعة', 'hall'), DetailField('الإجمالي', 'total_qty'),
                       DetailField('الصالح', 'usable_qty'), DetailField('الحالة', 'status')],
    ),
    'trainers': Resource(
        slug='trainers', model=Trainer, title='المدربون', singular='مدرب',
        icon='usercheck', description='المدربون الداخليون المعتمدون وبرامجهم.',
        columns=[
            Column('file_number', 'رقم الملف', sort_field='file_number', align='end'),
            Column('full_name', 'المدرب', sort_field='full_name'),
            Column('job_title', 'الوظيفة', sort_field='job_title'),
            Column('org_unit_name', 'الوحدة', filter='none', sort_field='org_unit_name'),
            Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: _status(o)),
            Column('accreditation_expiry', 'صلاحية الاعتماد', filter='none', align='end',
                   sort_field='accreditation_expiry', export=lambda o: o.accreditation_expiry or '—'),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['file_number', 'trainer_type', 'years_experience', 'qualifications', 'accreditation_date',
                     'accreditation_expiry', 'status', 'programs'],
        search_fields=['file_number', 'full_name', 'job_title', 'org_unit_name', 'phone'],
        select_related=(), prefetch_related=('programs',), order_by=('full_name',),
        employee_source=True,
        detail_fields=[DetailField('رقم الملف', 'file_number'), DetailField('الاسم', 'full_name'),
                       DetailField('الوظيفة', 'job_title'), DetailField('الوحدة', 'org_unit_name'),
                       DetailField('الهاتف', 'phone'), DetailField('البريد', 'email'),
                       DetailField('سنوات الخبرة', 'years_experience'), DetailField('الاعتماد', 'accreditation_date')],
    ),
    'coordinators': Resource(
        slug='coordinators', model=Coordinator, title='منسقو التدريب', singular='منسق',
        icon='users', description='منسقو التدريب الداخلي والخارجي ومراكزهم.',
        columns=[
            Column('file_number', 'رقم الملف', sort_field='file_number', align='end'),
            Column('full_name', 'المنسق', sort_field='full_name'),
            Column('job_title', 'الوظيفة', sort_field='job_title'),
            Column('coordination_type', 'نوع التنسيق', filter='select', sort_field='coordination_type',
                   export=lambda o: o.get_coordination_type_display()),
            Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
                   options=[{'value': '1', 'label': 'نشط'}, {'value': '0', 'label': 'غير نشط'}],
                   export=lambda o: 'نشط' if o.is_active else 'غير نشط'),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['file_number', 'coordination_type', 'start_date', 'end_date', 'is_active',
                     'centers'],
        search_fields=['file_number', 'full_name', 'job_title'],
        prefetch_related=('centers',), order_by=('full_name',),
        employee_source=True,
        detail_fields=[DetailField('رقم الملف', 'file_number'), DetailField('الاسم', 'full_name'),
                       DetailField('الوظيفة', 'job_title'), DetailField('نوع التنسيق', 'coordination_type'),
                       DetailField('نشط', 'is_active', 'bool')],
    ),
    'external-entities': Resource(
        slug='external-entities', model=ExternalEntity, title='جهات التدريب الخارجية', singular='جهة',
        icon='briefcase', description='الجهات الخارجية المعتمدة وتعاقداتها.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'الجهة', sort_field='name'),
            Column('entity_type', 'النوع', filter='select', filter_field='entity_type_id', cast='int',
                   sort_field='entity_type__name', export=lambda o: o.entity_type.name if o.entity_type else '—'),
            Column('contact_person', 'مسئول التواصل', sort_field='contact_person'),
            Column('phone', 'الهاتف', filter='none', align='end'),
            Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: _status(o)),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['name', 'entity_type', 'address', 'contact_person', 'phone', 'email',
                     'accreditation_info', 'status'],
        search_fields=['code', 'name', 'contact_person', 'phone', 'address'],
        prefetch_related=('contracts',), order_by=('name',),
        detail_fields=[DetailField('الكود', 'code'), DetailField('الجهة', 'name'),
                       DetailField('النوع', 'entity_type'), DetailField('مسئول التواصل', 'contact_person'),
                       DetailField('الهاتف', 'phone'), DetailField('الحالة', 'status')],
    ),
    'materials': Resource(
        slug='materials', model=ScientificMaterial, title='المواد العلمية', singular='مادة',
        icon='book', description='المواد العلمية وإصداراتها وربطها بالبرامج.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'المادة', sort_field='name'),
            Column('category', 'التصنيف', filter='select', filter_field='category_id', cast='int',
                   sort_field='category__name', export=lambda o: o.category.name if o.category else '—'),
            Column('current_version', 'الإصدار الحالي', filter='none',
                   export=lambda o: o.current_version.version_no if o.current_version else '—'),
            Column('content_owners', 'مالكو المحتوى', filter='none',
                   export=lambda o: '\n'.join(f'- {e.full_name}' for e in o.content_owners.all()) or '—'),
            Column('content_owner_name', 'مراجع المحتوى', filter='none', sort_field='content_owner_name'),
            Column('programs', 'البرامج المرتبطة', filter='select', filter_field='programs', cast='int',
                   export=lambda o: '، '.join(sorted((p.name for p in o.programs.all()),
                                                    key=lambda n: n)) or '—'),
            Column('is_active', 'الحالة', filter='select', cast='bool', sort_field='is_active',
                   options=[{'value': '1', 'label': 'نشطة'}, {'value': '0', 'label': 'غير نشطة'}],
                   export=lambda o: 'نشطة' if o.is_active else 'غير نشطة'),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['name', 'category', 'content_owners',
                     'content_owner_file_number', 'content_owner_name', 'is_active',
                     'description', 'programs'],
        search_fields=['code', 'name', 'description', 'content_owner_name'],
        select_related=('category',), prefetch_related=('programs', 'versions', 'content_owners'), order_by=('name',),
        detail_fields=[DetailField('الكود', 'code'), DetailField('المادة', 'name'),
                       DetailField('التصنيف', 'category'), DetailField('مراجع المحتوى', 'content_owner_name'),
                       DetailField('نشطة', 'is_active', 'bool')],
    ),
    'programs': Resource(
        slug='programs', model=TrainingProgram, title='البرامج التدريبية', singular='برنامج',
        icon='cap', description='التعريف المعتمد للبرامج التدريبية والوظائف المستهدفة والمواد.',
        columns=[
            Column('code', 'الكود', sort_field='code', align='end'),
            Column('name', 'البرنامج', sort_field='name'),
            Column('category', 'التصنيف', filter='select', filter_field='category_id', cast='int',
                   sort_field='category__name', export=lambda o: o.category.name if o.category else '—'),
            Column('allowed_delivery_type', 'نوع التنفيذ', filter='select', sort_field='allowed_delivery_type',
                   export=lambda o: o.get_allowed_delivery_type_display()),
            Column('suggested_days', 'الأيام', filter='none', align='end', sort_field='suggested_days'),
            Column('status', 'الحالة', filter='select', sort_field='status', export=lambda o: _status(o)),
            Column('actions', '', filter='none', exportable=False),
        ],
        form_fields=['name', 'category', 'description', 'objectives',
                     'allowed_delivery_type', 'suggested_days', 'suggested_hours', 'recommended_capacity',
                     'pass_method', 'min_attendance_percent', 'pass_score',
                     'status', 'target_jobs', 'material_versions', 'prerequisites'],
        search_fields=['code', 'name', 'description', 'objectives'],
        select_related=('category',), prefetch_related=('target_jobs', 'material_versions', 'prerequisites'),
        order_by=('name',),
        detail_fields=[DetailField('الكود', 'code'), DetailField('البرنامج', 'name'),
                       DetailField('التصنيف', 'category'), DetailField('نوع التنفيذ', 'allowed_delivery_type'),
                       DetailField('الأيام', 'suggested_days'), DetailField('الساعات', 'suggested_hours'),
                       DetailField('طريقة الاجتياز', 'pass_method'), DetailField('الحالة', 'status')],
    ),

}
