"""مصدر التنقل الموحّد — مطابق لقائمة تطبيق Angular الأصلية.

أربع قوائم سياقية تمامًا كما في `client/src/app/layout/shell.ts`:
``PORTAL_NAV`` و``ADMIN_NAV`` و``SYSTEM_ADMIN_NAV`` و``TRAINING_NAV``،
ولا تُبنى القائمة بخلط مجموعات من تطبيقات مختلفة. يختار السياق حسب مسار
الطلب الحالي، ثم تُفلتر العناصر بالوحدات والقدرات بنفس ترتيب الأصل.
"""

from django.urls import NoReverseMatch, reverse

from accounts.permissions import Caps

# ---------------------------------------------------------------------------
# القوائم الأصلية
# ---------------------------------------------------------------------------

PORTAL_NAV = [
    {
        'label': 'بوابة خدمات العاملين',
        'icon': 'home',
        'items': [
            {'label': 'الصفحة الرئيسية', 'name': 'core:home', 'icon': 'home'},
            {'label': 'دليل الخدمات', 'name': 'selfservice:services', 'icon': 'grid'},
            {'label': 'ملفي الوظيفي', 'name': 'core:profile', 'icon': 'user'},
            {'label': 'إعلانات التوظيف', 'name': 'selfservice:announcements', 'icon': 'megaphone'},
        ],
    },
    {
        'label': 'طلباتي ومهامي',
        'icon': 'clipboard',
        'items': [
            {'label': 'طلباتي', 'name': 'selfservice:my_requests', 'icon': 'clipboard', 'capability': Caps.REQUEST_SUBMIT},
            {'label': 'مهامي', 'name': 'workflow:my_tasks', 'icon': 'inbox', 'capability': Caps.TASK_VIEW, 'badge': 'tasks'},
            {'label': 'ترشيحاتي', 'name': 'training:my_nominations', 'icon': 'usercheck',
             'module': 'training', 'capability': Caps.TRAINING_VIEW},
            {'label': 'مهام الترشيح', 'name': 'training:nominations', 'icon': 'clipboard',
             'module': 'training', 'capability': Caps.TRAINING_NOMINATIONS},
            {'label': 'تدريباتي', 'name': 'training:my_trainings', 'icon': 'award',
             'module': 'training', 'capability': Caps.TRAINING_VIEW},
            {'label': 'استبياناتي', 'name': 'training:my_evaluations', 'icon': 'award',
             'module': 'training', 'capability': Caps.TRAINING_VIEW},
            {'label': 'الإشعارات', 'name': 'core:notifications', 'icon': 'bell'},
        ],
    },
    {
        'label': 'التطبيقات',
        'icon': 'grid',
        'items': [
            {'label': 'مركز التطبيقات', 'name': 'core:admin_portal', 'icon': 'grid'},
            {'label': 'تطبيق التدريب', 'name': 'training:dashboard', 'icon': 'cap',
             'module': 'training', 'capability': Caps.TRAINING_VIEW},
            {'label': 'إدارة النظام', 'name': 'core:system_home', 'icon': 'shield',
             'module': 'system-admin', 'capability': Caps.ADMIN},
        ],
    },
]

ADMIN_NAV = [
    {
        'label': 'بوابة الإدارة',
        'icon': 'shield',
        'module': 'system-admin',
        'items': [
            {'label': 'مركز التطبيقات', 'name': 'core:admin_portal', 'icon': 'grid', 'module': 'system-admin'},
            {'label': 'إدارة النظام', 'name': 'core:system_home', 'icon': 'settings',
             'module': 'system-admin', 'capability': Caps.ADMIN},
        ],
    },
    {
        'label': 'التنقل',
        'icon': 'layers',
        'items': [
            {'label': 'بوابة خدمات العاملين', 'name': 'core:home', 'icon': 'home'},
            {'label': 'الملف الشخصي', 'name': 'core:profile', 'icon': 'user'},
            {'label': 'تطبيق التدريب', 'name': 'training:dashboard', 'icon': 'cap',
             'module': 'training', 'capability': Caps.TRAINING_VIEW},
        ],
    },
]

SYSTEM_ADMIN_NAV = [
    {
        'label': 'إدارة النظام',
        'icon': 'shield',
        'items': [
            {'label': 'نظرة عامة', 'name': 'core:system_home', 'icon': 'grid', 'capability': Caps.ADMIN},
            {'label': 'المستخدمون والصلاحيات', 'name': 'accounts:users', 'icon': 'users', 'capability': Caps.ADMIN},
            {'label': 'إعدادات النظام', 'name': 'core:settings', 'icon': 'settings', 'capability': Caps.ADMIN},
            {'label': 'سجل التدقيق', 'name': 'core:audit', 'icon': 'clock', 'capability': Caps.AUDIT_VIEW},
            {'label': 'المحافظات والمدن', 'name': 'core:geography', 'icon': 'globe', 'capability': Caps.ADMIN},
            {'label': 'تكامل SAP', 'name': 'core:integration', 'icon': 'link', 'capability': Caps.INTEGRATION},
            {'label': 'قوالب الإشعارات', 'name': 'core:notification_templates', 'icon': 'mail', 'capability': Caps.ADMIN},
            {'label': 'أنواع طلبات الخدمات', 'name': 'selfservice:types', 'icon': 'file', 'capability': Caps.REQUEST_MANAGE},
        ],
    },
    {
        'label': 'نظام التدريب',
        'icon': 'cap',
        'items': [
            {'label': 'إعداد استبيانات التقييم', 'name': 'training:evaluations', 'icon': 'star',
             'capability': Caps.TRAINING_MASTERS},
            {'label': 'قوائم قيم الاحتياجات', 'name': 'training:needs_lookups', 'icon': 'filter', 'capability': Caps.ADMIN},
            {'label': 'أنواع التجهيزات', 'name': 'training:equipment_types', 'icon': 'monitor',
             'capability': Caps.TRAINING_MASTERS},
            {'label': 'أنواع جهات التدريب الخارجية', 'name': 'training:entity_types', 'icon': 'briefcase',
             'capability': Caps.TRAINING_MASTERS},
        ],
    },
    {
        'label': 'التنقل',
        'icon': 'layers',
        'items': [
            {'label': 'بوابة الإدارة', 'name': 'core:admin_portal', 'icon': 'grid', 'module': 'system-admin'},
            {'label': 'بوابة خدمات العاملين', 'name': 'core:home', 'icon': 'home'},
            {'label': 'تطبيق التدريب', 'name': 'training:dashboard', 'icon': 'cap',
             'module': 'training', 'capability': Caps.TRAINING_VIEW},
        ],
    },
]

TRAINING_NAV = [
    {
        'label': 'تطبيق إدارة التدريب',
        'icon': 'cap',
        'items': [
            {'label': 'لوحة مؤشرات التدريب', 'name': 'training:dashboard', 'icon': 'chart', 'capability': Caps.TRAINING_VIEW},
            {'label': 'البرامج التدريبية', 'name': 'training:programs', 'icon': 'cap', 'capability': Caps.TRAINING_MASTERS},
        ],
    },
    {
        'label': 'البيانات الأساسية',
        'icon': 'layers',
        'items': [
            {'label': 'تصنيفات التدريب', 'name': 'training:categories', 'icon': 'layers', 'capability': Caps.TRAINING_MASTERS},
            {'label': 'مراكز التدريب', 'name': 'training:centers', 'icon': 'building', 'capability': Caps.TRAINING_MASTERS},
            {'label': 'المدربون', 'name': 'training:trainers', 'icon': 'usercheck', 'capability': Caps.TRAINING_MASTERS},
            {'label': 'منسقو التدريب', 'name': 'training:coordinators', 'icon': 'users', 'capability': Caps.TRAINING_MASTERS},
            {'label': 'جهات التدريب الخارجية', 'name': 'training:external_entities', 'icon': 'briefcase',
             'capability': Caps.TRAINING_MASTERS},
            {'label': 'المواد العلمية', 'name': 'training:materials', 'icon': 'book', 'capability': Caps.TRAINING_MASTERS},
            {'label': 'استبيانات التقييم', 'name': 'training:evaluations', 'icon': 'star',
             'capability': Caps.TRAINING_VIEW},
        ],
    },
    {
        'label': 'التخطيط والاحتياجات',
        'icon': 'clipboard',
        'items': [
            {'label': 'عمليات حصر الاحتياجات', 'name': 'training:needs_surveys', 'icon': 'clipboard',
             'capability': Caps.TRAINING_NEEDS_REVIEW},
            {'label': 'مراجعة الاحتياجات التدريبية', 'name': 'training:needs', 'icon': 'list',
             'capability': Caps.TRAINING_NEEDS_REVIEW},
            {'label': 'الخطط التدريبية', 'name': 'training:plans', 'icon': 'chart', 'capability': Caps.TRAINING_PLANS},
        ],
    },
    {
        'label': 'الأحداث والتنفيذ',
        'icon': 'calendar',
        'items': [
            {'label': 'الأحداث التدريبية', 'name': 'training:events', 'icon': 'calendar',
             'capability': (Caps.TRAINING_EVENTS, Caps.TRAINING_APPROVE)},
            {'label': 'تنسيق التدريب', 'name': 'training:operations', 'icon': 'users',
             'capability': (Caps.TRAINING_OPERATIONS, Caps.TRAINING_COORDINATION)},
            {'label': 'جدول القاعات', 'name': 'training:hall_bookings', 'icon': 'door',
             'capability': Caps.TRAINING_OPERATIONS},
        ],
    },
    {
        'label': 'سجلات التدريب والمكافآت',
        'icon': 'file',
        'items': [
            {'label': 'سجل الموظف', 'name': 'training:employee_records', 'icon': 'users',
             'capability': Caps.TRAINING_REGISTRATIONS},
            {'label': 'تدريب خارج المنظمة', 'name': 'training:external_registrations', 'icon': 'award',
             'capability': Caps.TRAINING_REGISTRATIONS},
            {'label': 'مكافآت المدربين والمنسقين', 'name': 'training:rewards', 'icon': 'wallet',
             'capability': (Caps.TRAINING_REWARDS, Caps.TRAINING_OPERATIONS, Caps.TRAINING_SUPERVISE)},
        ],
    },
    {
        'label': 'التقارير',
        'icon': 'chart',
        'items': [
            {'label': 'تقارير التدريب', 'name': 'training:reports', 'icon': 'chart',
             'capability': Caps.TRAINING_REPORTS},
            {'label': 'ردود الاستبيانات', 'name': 'training:evaluation_responses', 'icon': 'clipboard',
             'capability': Caps.TRAINING_VIEW},
        ],
    },
    {
        'label': 'الانتقالات',
        'icon': 'layers',
        'items': [
            {'label': 'بوابة خدمات العاملين', 'name': 'core:home', 'icon': 'home'},
            {'label': 'مركز التطبيقات', 'name': 'core:admin_portal', 'icon': 'grid'},
            {'label': 'إدارة النظام', 'name': 'core:system_home', 'icon': 'shield',
             'module': 'system-admin', 'capability': Caps.ADMIN},
        ],
    },
]

# شاشات فرعية تُبرز عنصر القائمة الأب وتورّث مساره في breadcrumbs.
NAV_ALIASES = {
    'core:apps': 'core:admin_portal',
    'selfservice:detail': 'selfservice:my_requests',
    'selfservice:edit': 'selfservice:my_requests',
    'selfservice:submit': 'selfservice:my_requests',
    'selfservice:close': 'selfservice:my_requests',
    'selfservice:withdraw': 'selfservice:my_requests',
    'selfservice:decide': 'selfservice:my_requests',
    'selfservice:queue': 'selfservice:my_requests',
    'selfservice:types': 'selfservice:types',
    'selfservice:type_create': 'selfservice:types',
    'selfservice:type_edit': 'selfservice:types',
    'accounts:user_create': 'accounts:users',
    'accounts:user_edit': 'accounts:users',
    'accounts:role_create': 'accounts:users',
    'accounts:role_edit': 'accounts:users',
    'core:reference': 'core:settings',
    'core:geography': 'core:geography',
    'training:programs_detail': 'training:programs',
    'training:programs_create': 'training:programs',
    'training:programs_edit': 'training:programs',
    'training:centers_detail': 'training:centers',
    'training:center_halls': 'training:centers',
    'training:center_equipment': 'training:centers',
    'training:hall_equipment': 'training:centers',
    'training:halls': 'training:centers',
    'training:halls_detail': 'training:centers',
    'training:halls_create': 'training:centers',
    'training:halls_edit': 'training:centers',
    'training:halls_delete': 'training:centers',
    'training:equipment': 'training:centers',
    'training:equipment_detail': 'training:centers',
    'training:equipment_create': 'training:centers',
    'training:equipment_edit': 'training:centers',
    'training:equipment_delete': 'training:centers',
    'training:centers_create': 'training:centers',
    'training:centers_edit': 'training:centers',
    'training:trainers_detail': 'training:trainers',
    'training:trainers_create': 'training:trainers',
    'training:trainers_edit': 'training:trainers',
    'training:external_entities_detail': 'training:external_entities',
    'training:external_entities_create': 'training:external_entities',
    'training:external_entities_edit': 'training:external_entities',
    'training:materials_detail': 'training:materials',
    'training:materials_create': 'training:materials',
    'training:materials_edit': 'training:materials',
    'training:need_detail': 'training:needs',
    'training:need_create': 'training:needs',
    'training:need_edit': 'training:needs',
    'training:survey_detail': 'training:needs_surveys',
    'training:survey_create': 'training:needs_surveys',
    'training:survey_edit': 'training:needs_surveys',
    'training:plan_detail': 'training:plans',
    'training:plan_create': 'training:plans',
    'training:plan_edit': 'training:plans',
    'training:event_detail': 'training:events',
    'training:event_create': 'training:events',
    'training:event_edit': 'training:events',
    'training:report_detail': 'training:reports',
    'training:report_kind': 'training:reports',
    'training:report_events': 'training:reports',
    'training:report_nominations': 'training:reports',
    'training:report_results': 'training:reports',
    'training:report_costs': 'training:reports',
    'training:registration_create': 'training:events',
    'training:my_registrations': 'training:my_trainings',
    'training:employee_trainings': 'training:my_trainings',
    'training:external_training_create': 'training:external_registrations',
    'training:external_training_detail': 'training:external_registrations',
    'training:nomination_detail': 'training:nominations',
    'training:evaluate': 'training:my_evaluations',
    'training:evaluation_create': 'training:evaluations',
    'training:evaluation_detail': 'training:evaluations',
    'training:evaluation_preview': 'training:evaluations',
    'training:evaluation_response_detail': 'training:evaluation_responses',
    'training:evaluation_paper_print': 'training:operations',
    'training:evaluation_paper_batch': 'training:operations',
    'training:evaluation_paper': 'training:operations',
    'accounts:roles': 'accounts:users',
    'selfservice:create': 'selfservice:my_requests',
    'training:my_certificates': 'training:my_trainings',
    'training:my_results': 'training:my_trainings',
    'training:nomination_apology': 'training:nominations',
    'training:my_needs_tasks': 'training:needs_surveys',
    'training:reward_settings': 'training:rewards',
    'training:reward_setting_create': 'training:rewards',
    'training:reward_setting_edit': 'training:rewards',
    'training:reward_statements': 'training:rewards',
    'training:reward_statement_create': 'training:rewards',
    'training:reward_statement_detail': 'training:rewards',
    'training:results': 'training:operations',
    'training:scores': 'training:operations',
    'training:attendance': 'training:operations',
    'training:day_execution': 'training:operations',
    'training:group_workspace': 'training:operations',
    'training:assessment_create': 'training:operations',
    'training:assessment_edit': 'training:operations',
    'training:certificates': 'training:operations',
    'training:certificate_issue': 'training:operations',
    'training:records': 'training:dashboard',
    'training:employee_trainings': 'training:employee_records',
}

# عناوين breadcrumb المخصّصة للشاشات الفرعية.
CRUMB_LABELS = {
    'training:assignment_orders': 'أوامر الإسناد',
    'training:plan_detail': 'تفاصيل الخطة',
    'training:event_detail': 'تفاصيل الحدث',
    'training:survey_detail': 'تفاصيل عملية الحصر',
    'training:need_detail': 'تفاصيل الاحتياج',
    'training:nomination_detail': 'تفاصيل الترشيح',
    'training:evaluation_detail': 'تفاصيل الاستبيان',
    'training:evaluation_response_detail': 'تفاصيل رد الاستبيان',
    'training:reward_statement_detail': 'تفاصيل البيان',
    'training:certificate_verify': 'التحقق من شهادة',
    'training:external_training_detail': 'تفاصيل الدورة الخارجية',
    'training:external_training_create': 'تسجيل دورة خارجية',
    'training:registration_create': 'إضافة مشارك',
    'training:employee_trainings': 'سجل التدريب',
    'training:my_trainings': 'تدريباتي',
    'training:certificate_issue': 'إصدار الشهادات',
    'training:evaluation_paper': 'إدخال الاستمارات',
    'training:evaluation_paper_print': 'طباعة الاستمارات',
    'training:evaluation_paper_batch': 'دفعة استمارات جديدة',
    'training:my_certificates': 'شهاداتي',
    'training:my_results': 'نتائجي',
    'training:nomination_apology': 'اعتذار عن الترشيح',
    'accounts:roles': 'الأدوار والصلاحيات',
    'selfservice:create': 'طلب جديد',
    'training:records': 'سجل المؤشرات',
    'training:halls': 'القاعات التدريبية',
    'training:halls_detail': 'تفاصيل القاعة',
    'training:halls_create': 'إضافة قاعة',
    'training:halls_edit': 'تعديل قاعة',
    'training:halls_delete': 'حذف قاعة',
    'training:equipment': 'التجهيزات',
    'training:equipment_detail': 'تفاصيل التجهيز',
    'training:equipment_create': 'إضافة تجهيز',
    'training:equipment_edit': 'تعديل تجهيز',
    'training:equipment_delete': 'حذف تجهيز',
    'training:center_halls': 'قاعات المركز',
    'training:center_equipment': 'تجهيزات المركز',
    'training:hall_equipment': 'تجهيزات القاعة',
    'accounts:user_create': 'مستخدم جديد',
    'accounts:user_edit': 'تعديل مستخدم',
    'accounts:role_create': 'دور جديد',
    'accounts:role_edit': 'تعديل دور',
}

# أيقونة رأس الصفحة الافتراضية عند عدم تحديدها في العرض.
ICON_OVERRIDES = {
    'training:my_evaluations': 'award',
    'training:evaluate': 'award',
    'training:needs_lookups': 'filter',
    'training:assignment_orders': 'file',
    'training:rewards': 'wallet',
}

MODULE_LABELS = {
    'portal': 'بوابة خدمات العاملين',
    'training': 'موديول التدريب',
    'system-admin': 'إدارة النظام',
}

ADMIN_PATHS = ('/system-admin', '/users', '/roles', '/audit', '/reference', '/manage')
ADMIN_ENTRY_PATHS = ('/admin-portal', '/apps')
TRAINING_PATHS = ('/training',)


def _area_for(path, view_name):
    if view_name == 'core:apps' or path.startswith(ADMIN_ENTRY_PATHS):
        return 'admin'
    if path.startswith(TRAINING_PATHS):
        return 'training'
    if path.startswith(ADMIN_PATHS):
        return 'system-admin'
    return 'portal'


def _nav_for(area):
    if area == 'training':
        return TRAINING_NAV
    if area == 'system-admin':
        return SYSTEM_ADMIN_NAV
    if area == 'admin':
        return ADMIN_NAV
    return PORTAL_NAV


_NAV_AREA_KEYS = (
    ('portal', PORTAL_NAV),
    ('admin', ADMIN_NAV),
    ('system-admin', SYSTEM_ADMIN_NAV),
    ('training', TRAINING_NAV),
)


def _nav_memberships(name):
    """القوائم التي يظهر فيها عنصر بنفس الاسم — لتحديد سياق الشاشة الفعلي."""
    return {
        key for key, nav in _NAV_AREA_KEYS
        for group in nav
        for item in group['items']
        if item['name'] == name
    }


def _capability_allowed(user, capability):
    if not capability:
        return True
    capabilities = capability if isinstance(capability, (tuple, list)) else (capability,)
    return user.has_any(*capabilities)


def _translate_item(item, user, active_name, badges, current_path):
    if item.get('module') and not user.has_module(item['module']):
        return None
    if not _capability_allowed(user, item.get('capability')):
        return None
    try:
        url = reverse(item['name'])
    except NoReverseMatch:
        return None
    return {
        'label': item['label'],
        'icon': item['icon'],
        'url': url,
        'name': item['name'],
        'badge': badges.get(item.get('badge'), 0),
        'active': active_name == item['name'] or current_path == url,
    }


def _find_item(name):
    for nav in (PORTAL_NAV, ADMIN_NAV, SYSTEM_ADMIN_NAV, TRAINING_NAV):
        for group in nav:
            for item in group['items']:
                if item['name'] == name:
                    return group, item
    return None, None


_NAV_ITEM_NAMES = {
    item['name']
    for _, nav in _NAV_AREA_KEYS
    for group in nav
    for item in group['items']
}

_SUB_VIEW_PREFIXES = (
    ('_detail', 'تفاصيل'),
    ('_create', 'إضافة'),
    ('_edit', 'تعديل'),
    ('_delete', 'حذف'),
)


def _canonical_name(view_name):
    """الاسم القياسي للقائمة الأم — يدعم الأسماء الصريحة في NAV_ALIASES
    وأي شاشة فرعية '<عنصر>_<تفاصيل|إضافة|تعديل|حذف>' لعنصر موجود في القوائم."""
    canonical = NAV_ALIASES.get(view_name, view_name)
    if canonical != view_name:
        return canonical
    for suffix, _ in _SUB_VIEW_PREFIXES:
        if view_name.endswith(suffix):
            base = view_name[: -len(suffix)]
            if base in _NAV_ITEM_NAMES:
                return base
    return view_name


def _sub_view_label(view_name, canonical):
    """عنوان شاشة فرعية مباشرة لعنصر قائمة: 'تفاصيل القاعات' مثلًا."""
    if view_name == canonical:
        return None
    for suffix, prefix in _SUB_VIEW_PREFIXES:
        if view_name.endswith(suffix) and view_name[: -len(suffix)] == canonical:
            _, item = _find_item(canonical)
            if item:
                return f'{prefix} {item["label"]}'
    return None


def _current_label(view_name, canonical):
    if view_name in CRUMB_LABELS:
        return CRUMB_LABELS[view_name]
    sub = _sub_view_label(view_name, canonical)
    if sub:
        return sub
    _, item = _find_item(canonical)
    return item['label'] if item else 'بوابة موارد بلس'


def _breadcrumbs(request, view_name, canonical, area):
    if view_name == 'core:home' or request.path.rstrip('/') in ('', '/home'):
        return [], None

    trail = [{'label': 'الرئيسية', 'url': reverse('core:home')}]

    if area == 'training':
        if canonical != 'training:dashboard':
            trail.append({'label': 'التدريب', 'url': reverse('training:dashboard')})
    elif area == 'system-admin' and canonical != 'core:system_home':
        trail.append({'label': 'الإدارة', 'url': reverse('core:admin_portal')})
        trail.append({'label': 'إدارة النظام', 'url': reverse('core:system_home')})

    chain = getattr(request, 'breadcrumb_chain', None)
    if chain is not None:
        trail.extend(crumb for crumb in chain if crumb.get('label'))
    else:
        current = _current_label(view_name, canonical)
        if view_name != canonical:
            _, item = _find_item(canonical)
            if item and item['label'] != current:
                try:
                    parent_url = reverse(canonical)
                except NoReverseMatch:
                    parent_url = None
                trail.append({'label': item['label'], 'url': parent_url})
        trail.append({'label': current, 'url': None})

    back = next((crumb for crumb in reversed(trail[:-1]) if crumb.get('url')), None)
    return trail, back


def _app_switcher(user, area):
    """زر تبديل واحد في الشريط العلوي بين البوابتين الرئيسيتين:
    من بوابة خدمات العاملين إلى مركز التطبيقات، ومن أي سياق آخر
    (تطبيق/إدارة) عودة إلى بوابة خدمات العاملين.
    الوصول إلى باقي التطبيقات وإدارة النظام يتم من مركز التطبيقات نفسه."""
    if area == 'portal':
        return {'label': 'مركز التطبيقات', 'icon': 'grid',
                'url': reverse('core:admin_portal')}
    return {'label': 'بوابة خدمات العاملين', 'icon': 'home',
            'url': reverse('core:home')}


def navigation(request):
    user = getattr(request, 'user', None)
    base = {
        'nav_groups': [],
        'breadcrumbs': [],
        'breadcrumb_back': None,
        'unread_notifications': 0,
        'open_tasks': 0,
        'theme': request.COOKIES.get('mp_theme', 'light'),
        'nav_collapsed': request.COOKIES.get('mp_collapsed') == '1',
        'bell_notifications': [],
        'bell_tasks': [],
        'can_view_tasks': False,
        'can_admin': False,
        'can_training': False,
        'app_switcher': {},
        'current_module': '',
        'current_area': 'portal',
        'page_icon': 'grid',
        'screen_title': '',
    }
    if not user or not user.is_authenticated:
        return base

    from core.models import Notification
    from workflow.models import Task

    match = request.resolver_match
    view_name = match.view_name if match else ''
    canonical = _canonical_name(view_name)
    area = _area_for(request.path, view_name)
    # شاشة مسجّلة حصريًا في قائمة «إدارة النظام» تبقى في سياقها مهما كان مسار URL
    # (مثل قوائم قيم الاحتياجات التي تعيش تحت /training/needs-lookups/).
    if area != 'system-admin' and _nav_memberships(canonical) == {'system-admin'}:
        area = 'system-admin'

    unread = Notification.objects.inbox(user).filter(read_at__isnull=True).count()
    can_view_tasks = user.has_cap(Caps.TASK_VIEW)
    tasks = Task.objects.for_user(user).count() if can_view_tasks else 0
    badges = {'notifications': unread, 'tasks': tasks}

    groups = []
    active_group = None
    for group in _nav_for(area):
        if group.get('module') and not user.has_module(group['module']):
            continue
        items = []
        for item in group['items']:
            translated = _translate_item(item, user, canonical, badges, request.path)
            if translated:
                items.append(translated)
        if not items:
            continue
        is_open = any(item['active'] for item in items)
        if is_open:
            active_group = group['label']
        groups.append({
            'label': group['label'],
            'icon': group['icon'],
            'items': items,
            'open': is_open,
        })

    if groups and active_group is None:
        groups[0]['open'] = True

    breadcrumbs, back = _breadcrumbs(request, view_name, canonical, area)

    _, item = _find_item(canonical)
    base.update(
        screen_title=_current_label(view_name, canonical),
        nav_groups=groups,
        breadcrumbs=breadcrumbs,
        breadcrumb_back=back,
        can_admin=user.has_module('system-admin') and user.has_cap(Caps.ADMIN),
        can_training=user.has_module('training') and user.has_cap(Caps.TRAINING_VIEW),
        app_switcher=_app_switcher(user, area),
        unread_notifications=unread,
        open_tasks=tasks,
        can_view_tasks=can_view_tasks,
        current_module=area,
        current_area=area,
        page_icon=ICON_OVERRIDES.get(canonical) or (item['icon'] if item else 'grid'),
        bell_notifications=list(
            Notification.objects.inbox(user).recent()[:7]
        ),
        bell_tasks=list(
            Task.objects.for_user(user).select_related('requester')[:5]
        ) if can_view_tasks else [],
    )
    return base
