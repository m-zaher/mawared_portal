"""كتالوج تقارير التدريب: التعريفات والفلاتر الثابتة وتنسيق القيم."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils.html import format_html

from .models import NameOf, Statuses


def _opts(*pairs):
    return [{'value': value, 'label': label} for value, label in pairs]


NEED_STATUSES = _opts(
    (Statuses.DRAFT, 'مسودة'), (Statuses.NEED_SENT, 'بانتظار اعتماد الجهة'),
    (Statuses.NEED_PENDING_REVIEW, 'قيد مراجعة التدريب'),
    (Statuses.NEED_INQUIRY, 'استفسار قائم'), (Statuses.APPROVED, 'مراجع ومقبول'),
    (Statuses.NEED_RETURNED, 'معاد للاستكمال'), (Statuses.NEED_EXCLUDED, 'مستبعد'),
    (Statuses.NEED_CONVERTED, 'مرتبط بخطة'),
    (Statuses.NEED_PLANNED_EXECUTION, 'مخطط للتنفيذ'), (Statuses.NEED_EXECUTED, 'تم التنفيذ'),
)
PRIORITIES = _opts((NameOf.HIGH, 'مرتفعة'), (NameOf.MEDIUM, 'متوسطة'), (NameOf.LOW, 'منخفضة'))
PLAN_STATUSES = _opts(
    (Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
    (Statuses.APPROVED, 'معتمد'), (Statuses.CLOSED, 'مغلق'),
)
PLAN_ITEM_STATUSES = _opts(
    (Statuses.DRAFT, 'مسودة'), (Statuses.PLANNED, 'مخطط'),
    (Statuses.IN_PROGRESS, 'جارٍ التنفيذ'), (Statuses.COMPLETED, 'منفذ'),
)
PROGRAM_STATUSES = _opts(
    (Statuses.DRAFT, 'مسودة'), (Statuses.APPROVED, 'معتمد'), (Statuses.SUSPENDED, 'موقوف'),
    (Statuses.STOPPED, 'متوقف'), (Statuses.EXPIRED, 'منتهي'),
)
EVENT_STATUSES = _opts(
    (Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
    (Statuses.APPROVED, 'معتمد'), (Statuses.OPEN_NOMINATION, 'مفتوح للترشيحات'),
    (Statuses.CLOSED_NOMINATION, 'مغلق للترشيحات'), (Statuses.IN_PROGRESS, 'جارٍ التنفيذ'),
    (Statuses.PENDING_RESULTS, 'قيد اعتماد النتائج'), (Statuses.COMPLETED, 'منفذ'),
    (Statuses.CANCELLED, 'ملغى'),
)
GROUP_STATUSES = _opts(
    (Statuses.PLANNED, 'مخططة'), (Statuses.IN_PROGRESS, 'جارٍ التنفيذ'),
    (Statuses.COMPLETED, 'منفذة'), (Statuses.CANCELLED, 'ملغاة'),
)
NOMINATION_STATUSES = _opts(
    ('Pending', 'مرشح مبدئي'), ('Confirmed', 'مرشح مؤكد'), ('Waitlist', 'قائمة انتظار'),
    ('Apology', 'معتذر'), ('Substituted', 'مستبدل'), ('Cancelled', 'ملغي'),
)
APOLOGY_TYPES = _opts(('Apology', 'اعتذار'), ('Substitution', 'استبدال'))
APPROVAL_STATUSES = _opts(
    (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'), (Statuses.APPROVED, 'معتمد'),
    (Statuses.REJECTED, 'مرفوض'), (Statuses.CANCELLED, 'ملغى'),
)
DELEGATION_STATUSES = _opts(
    ('Active', 'ساري'), ('Revoked', 'مسحوب'), ('Expired', 'منتهي'),
)
CONTRACT_STATUSES = _opts(
    ('Active', 'ساري'), ('Expired', 'منتهي'), ('Suspended', 'موقوف'),
)
ATTENDANCE_STATUSES = _opts(
    ('Present', 'حاضر'), ('Absent', 'غائب'), ('Partial', 'حضور جزئي'), ('Apology', 'اعتذار'),
)
RESULT_STATUSES = _opts(
    ('Passed', 'ناجح'), ('Failed', 'راسب'), ('Incomplete', 'غير مكتمل'),
    ('NoExam', 'بدون اختبار'), ('PendingReview', 'قيد المراجعة'),
)
CERTIFICATE_TYPES = _opts(('Pass', 'شهادة نجاح'), ('Attendance', 'شهادة حضور'))
EVALUATION_TYPES = _opts(
    ('Program', 'تقييم البرنامج'), ('Trainer', 'تقييم المدرب'),
    ('Provider', 'تقييم الجهة المنفذة'), ('Venue', 'تقييم موقع التدريب'),
    ('Impact', 'قياس أثر التدريب'),
)
ISSUE_STATUSES = _opts(('Open', 'مفتوحة'), ('Resolved', 'تم الحل'))
TRAINER_STATUSES = _opts(
    (Statuses.ACCREDITED, 'معتمد'), (Statuses.SUSPENDED, 'موقوف'),
    (Statuses.EXPIRED, 'منتهي'), (Statuses.STOPPED, 'متوقف'),
)
HALL_STATUSES = _opts(
    (Statuses.AVAILABLE, 'متاح'), (Statuses.MAINTENANCE, 'صيانة'), (Statuses.SUSPENDED, 'موقوف'),
)
HALL_TYPES = _opts(
    ('Lecture', 'قاعة محاضرات'), ('Lab', 'معمل حاسب آلي'), ('Workshop', 'ورشة عمل'),
    ('MultiPurpose', 'قاعة متعددة الأغراض'), ('Other', 'أخرى'),
)
EQUIPMENT_STATUSES = _opts(
    (Statuses.AVAILABLE, 'متاح'), (Statuses.MAINTENANCE, 'صيانة'), (Statuses.STOPPED, 'متوقف'),
)
ENTITY_STATUSES = _opts(
    (Statuses.ACCREDITED, 'معتمد'), (Statuses.SUSPENDED, 'موقوف'),
    (Statuses.EXPIRED, 'منتهي'), (Statuses.STOPPED, 'متوقف'),
)
DELIVERY_TYPES = _opts(
    (NameOf.INTERNAL, 'داخلي'), (NameOf.EXTERNAL, 'خارجي'), (NameOf.BOTH, 'داخلي أو خارجي'),
)
DELIVERY_MODES = _opts((NameOf.IN_PERSON, 'حضوري'), (NameOf.ONLINE, 'أونلاين'))
EVENT_SOURCES = _opts((NameOf.FROM_PLAN, 'من خطة'), (NameOf.EXCEPTIONAL, 'استثنائي'))
TEST_TYPES = _opts(
    ('Written', 'تحريري'), ('Practical', 'عملي'), ('Oral', 'شفوي'), ('Project', 'مشروع'),
)
REWARD_CATEGORIES = _opts(('Trainer', 'مدرب'), ('Coordinator', 'منسق'))
REWARD_STATUSES = _opts(
    (Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'), (Statuses.APPROVED, 'معتمد'),
)
COST_ITEMS = _opts(
    ('TrainerFees', 'أتعاب المدربين'), ('ExternalEntities', 'تكاليف الجهات الخارجية'),
    ('Transport', 'انتقالات'), ('Accommodation', 'إقامة'), ('Hospitality', 'ضيافة'),
    ('Materials', 'مواد علمية'), ('Equipment', 'تجهيزات'), ('Halls', 'قاعات'),
    ('ExamFees', 'رسوم اختبارات وشهادات'), ('Misc', 'مصروفات أخرى'),
)
BOOKING_STATUSES = _opts(
    (Statuses.DRAFT, 'مسودة'), (Statuses.PENDING_APPROVAL, 'قيد الاعتماد'),
    (Statuses.APPROVED, 'معتمد'), (Statuses.CANCELLED, 'ملغى'),
)
BOOKING_TYPES = _opts(
    ('Training', 'تدريب'), ('Maintenance', 'صيانة'), ('Unavailable', 'عدم إتاحة'),
    ('Event', 'فعالية'), ('Other', 'أخرى'),
)
TRAINING_SOURCES = _opts(('Organized', 'منظم'), ('Individual', 'فردي'))
PLACEMENT_TYPES = _opts((NameOf.HALL, 'داخل قاعة محددة'), (NameOf.SHARED, 'مشترك بالمركز'))
MONTHS = _opts(*[(str(month), label) for month, label in enumerate(
    ('يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو',
     'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر'), start=1)])

MAIN_CATEGORY = 'التقارير الأساسية'
CATEGORY_ORDER = [
    'التخطيط والاحتياجات',
    'البرامج والأحداث',
    'المجموعات والتنفيذ',
    'الترشيحات والاعتذارات',
    'الحضور',
    'النتائج والاختبارات',
    'استبيانات التقييم',
    'المدربون والموارد',
    'التكاليف',
    'التكامل',
    'الاستعلامات والبيانات',
]


def _date(key, label):
    return {'key': key, 'label': label, 'type': 'date'}


def _text(key, label):
    return {'key': key, 'label': label, 'type': 'text'}


def _select(key, label, options):
    return {'key': key, 'label': label, 'type': 'select', 'options': options}


def _lookup(key, label, source):
    return {'key': key, 'label': label, 'type': 'select', 'source': source}


FROM_DATE = _date('from', 'من تاريخ')
TO_DATE = _date('to', 'إلى تاريخ')


def _definition(key, title, description, category, icon, filters=(), totals=()):
    return {
        'key': key,
        'title': title,
        'description': description,
        'category': category,
        'icon': icon,
        'filters': list(filters),
        'totals': list(totals),
    }


MAIN_ORDER = [
    'plan-items', 'plan-execution', 'needs-planning', 'equipment', 'assignment-orders',
    'hall-bookings', 'employee-training-record', 'events-nominations', 'attendance-results',
    'evaluation-summary', 'costs-summary',
]


REPORT_DEFINITIONS = [
    _definition('needs', 'الاحتياجات التدريبية',
                'جميع الاحتياجات التدريبية المسجلة مع المصدر والأولوية والحالة وعدد المستهدفين.',
                CATEGORY_ORDER[0], 'filter',
                [_lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _lookup('categoryId', 'التصنيف', 'categories'),
                 _select('status', 'الحالة', NEED_STATUSES),
                 _select('priority', 'الأولوية', PRIORITIES), FROM_DATE, TO_DATE]),
    _definition('needs-summary', 'ملخص الاحتياجات حسب الوحدة',
                'تجميع الاحتياجات التدريبية لكل وحدة تنظيمية مع إجمالي المستهدفين والاحتياجات المرتفعة.',
                CATEGORY_ORDER[0], 'chart',
                [_lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _select('status', 'الحالة', NEED_STATUSES), FROM_DATE, TO_DATE]),
    _definition('plans', 'الخطط التدريبية',
                'الخطط التدريبية السنوية مع الميزانية التقديرية وعدد البنود وحالة الخطة.',
                CATEGORY_ORDER[0], 'chart',
                [_select('status', 'الحالة', PLAN_STATUSES), FROM_DATE, TO_DATE]),
    _definition('plan-items', 'الخطة التدريبية',
                'بيانات الخطة وسنتها وإصدارها وكافة بنودها وبرامجها وتصنيفاتها ونوع التنفيذ '
                'والفئات والوحدات المستهدفة والأعداد والفترات والتكاليف التقديرية مع الإجماليات.',
                MAIN_CATEGORY, 'clipboard',
                [_lookup('year', 'السنة', 'years'), _lookup('planId', 'الخطة', 'plans'),
                 _text('version', 'الإصدار'), _lookup('categoryId', 'التصنيف', 'categories'),
                 _select('deliveryType', 'نوع التنفيذ', DELIVERY_TYPES)],
                totals=['العدد المستهدف', 'عدد المجموعات', 'التكلفة التقديرية']),
    _definition('plan-execution', 'موقف تنفيذ الخطة التدريبية',
                'البرامج وبنود الخطة والأعداد المستهدفة والمخططة للتنفيذ والمرشحين ومن استكملوا '
                'والمجتازين والمتبقي ونسبة تحقيق المستهدف والتكاليف التقديرية والفعلية.',
                MAIN_CATEGORY, 'chart',
                [_lookup('year', 'السنة', 'years'), _lookup('planId', 'الخطة', 'plans'),
                 _lookup('programId', 'البرنامج', 'programs'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 FROM_DATE, TO_DATE, _select('status', 'حالة التنفيذ', PLAN_ITEM_STATUSES)],
                totals=['المستهدف', 'المخطط للتنفيذ', 'المرشحون', 'المستكملون', 'المجتازون',
                        'التكلفة التقديرية', 'التكلفة الفعلية']),
    _definition('needs-planning', 'موقف تخطيط الاحتياجات التدريبية',
                'الاحتياجات الواردة من الوحدات والأعداد المطلوبة والمعتمدة والبرامج المخصصة '
                'والأعداد المدرجة بالخطة والمتبقي دون تخطيط وموقف كل احتياج.',
                MAIN_CATEGORY, 'filter',
                [_lookup('cycleId', 'عملية الحصر', 'cycles'), _lookup('year', 'السنة', 'years'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _lookup('categoryId', 'التصنيف', 'categories'),
                 _lookup('programId', 'البرنامج', 'programs'),
                 _select('priority', 'الأولوية', PRIORITIES),
                 _select('status', 'حالة التخطيط', NEED_STATUSES)],
                totals=['العدد المطلوب', 'العدد المعتمد', 'المدرج بالخطة', 'المتبقي دون تخطيط']),
    _definition('programs', 'البرامج التدريبية',
                'دليل البرامج التدريبية المعتمدة مع التصنيف وأيام وساعات التدريب وطريقة النجاح.',
                CATEGORY_ORDER[1], 'briefcase',
                [_lookup('categoryId', 'التصنيف', 'categories'),
                 _select('status', 'الحالة', PROGRAM_STATUSES),
                 _select('deliveryType', 'نوع التدريب', DELIVERY_TYPES)]),
    _definition('events', 'الأحداث التدريبية',
                'الأحداث التدريبية المخططة والمنفذة مع البرنامج والفترة والعدد المستهدف وحالة الحدث.',
                CATEGORY_ORDER[1], 'calendar',
                [_lookup('programId', 'البرنامج', 'programs'),
                 _lookup('categoryId', 'التصنيف', 'categories'),
                 _select('status', 'الحالة', EVENT_STATUSES),
                 _select('deliveryType', 'نوع التدريب', DELIVERY_TYPES),
                 _select('deliveryMode', 'نمط التدريب', DELIVERY_MODES),
                 _select('source', 'مصدر', EVENT_SOURCES), FROM_DATE, TO_DATE]),
    _definition('events-summary', 'ملخص الأحداث حسب الحالة',
                'عدد الأحداث التدريبية وإجمالي المستهدفين لكل حالة.',
                CATEGORY_ORDER[1], 'chart',
                [_lookup('programId', 'البرنامج', 'programs'), FROM_DATE, TO_DATE]),
    _definition('event-targets', 'مستهدفات الأحداث حسب الوحدة',
                'الوحدات التنظيمية المستهدفة لكل حدث مع العدد المطلوب وآخر موعد للترشيح.',
                CATEGORY_ORDER[1], 'users',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits')]),
    _definition('assignment-orders', 'الموقف التنفيذي لأوامر الإسناد',
                'رقم الأمر والجهة المنفذة والبرامج المسندة والمقاعد والمجموعات المتعاقد عليها '
                'والمستخدمة والمنفذة والمتبقية والأحداث المرتبطة بكل أمر.',
                MAIN_CATEGORY, 'briefcase',
                [_lookup('providerId', 'الجهة الخارجية', 'providers'),
                 _lookup('contractId', 'أمر الإسناد', 'contracts'),
                 _lookup('programId', 'البرنامج', 'programs'),
                 FROM_DATE, TO_DATE, _select('status', 'الحالة', CONTRACT_STATUSES)],
                totals=['المقاعد المتعاقد عليها', 'المجموعات المتعاقد عليها',
                        'المقاعد المستخدمة', 'المقاعد المنفذة', 'المقاعد المتبقية']),
    _definition('events-nominations', 'الموقف التنفيذي للأحداث والترشيحات',
                'الأحداث والمجموعات ومواعيدها ومواقعها وحالاتها والسعات والمقاعد المخصصة '
                'والترشيحات المؤكدة وقوائم الانتظار والمقاعد المتبقية وموقف ترشيحات كل وحدة تنظيمية.',
                MAIN_CATEGORY, 'calendar',
                [_lookup('programId', 'البرنامج', 'programs'), _lookup('eventId', 'الحدث', 'events'),
                 FROM_DATE, TO_DATE, _lookup('centerId', 'المركز', 'centers'),
                 _lookup('providerId', 'الجهة الخارجية', 'providers'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _select('status', 'حالة التنفيذ', EVENT_STATUSES),
                 _select('nominationStatus', 'موقف الترشيحات', NOMINATION_STATUSES)]),
    _definition('groups', 'المجموعات التدريبية',
                'المجموعات التنفيذية للأحداث مع الفترة والسعة ومكان التنفيذ والقاعة والحالة.',
                CATEGORY_ORDER[2], 'users',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('centerId', 'المركز', 'centers'),
                 _select('status', 'الحالة', GROUP_STATUSES),
                 _select('deliveryType', 'نوع التدريب', DELIVERY_TYPES), FROM_DATE, TO_DATE]),
    _definition('group-schedule', 'الجدول الزمني للأنشطة',
                'أيام وأنشطة التدريب لكل مجموعة مع أوقات الجلسات والمدرب والقاعة.',
                CATEGORY_ORDER[2], 'calendar',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('trainerId', 'المدرب', 'trainers'), FROM_DATE, TO_DATE]),
    _definition('hall-bookings', 'حجوزات مراكز التدريب',
                'المركز والقاعة وتاريخ ووقت الحجز والبرنامج والحدث والمجموعة وعدد المتدربين '
                'وحالة الحجز وفترات الصيانة وعدم الإتاحة.',
                MAIN_CATEGORY, 'door',
                [_lookup('centerId', 'المركز', 'centers'), _lookup('hallId', 'القاعة', 'halls'),
                 FROM_DATE, TO_DATE, _lookup('programId', 'البرنامج', 'programs'),
                 _select('status', 'حالة الحجز', BOOKING_STATUSES)]),
    _definition('group-trainers', 'تكليفات المدربين',
                'تكليفات المدربين على المجموعات مع نوع التكليف والساعات المحتسبة وحالة التأكيد.',
                CATEGORY_ORDER[2], 'usercheck',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('trainerId', 'المدرب', 'trainers')]),
    _definition('group-equipment', 'تجهيزات المجموعات',
                'التجهيزات المطلوبة لكل مجموعة مع الكميات المتاحة والعجز ومصدر التوريد والحالة.',
                CATEGORY_ORDER[2], 'monitor',
                [_lookup('centerId', 'المركز', 'centers'),
                 _lookup('eventId', 'الحدث', 'events')]),
    _definition('group-materials', 'المواد العلمية للمجموعات',
                'المواد العلمية المقررة لكل مجموعة مع الإصدار ومستوى الوصول.',
                CATEGORY_ORDER[2], 'briefcase',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('categoryId', 'التصنيف', 'categories')]),
    _definition('group-issues', 'مشكلات التنفيذ',
                'المشكلات التي تعترض تنفيذ المجموعات مع التصنيف والحالة والحل.',
                CATEGORY_ORDER[2], 'alert',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('status', 'الحالة', ISSUE_STATUSES)]),
    _definition('nominations', 'الترشيحات',
                'المرشحون للأحداث التدريبية مع الوحدة والوظيفة والحالة وقائمة الانتظار.',
                CATEGORY_ORDER[3], 'usercheck',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _select('status', 'الحالة', NOMINATION_STATUSES), FROM_DATE, TO_DATE]),
    _definition('nominations-summary', 'ملخص الترشيحات حسب الوحدة',
                'تجميع حالات الترشيح لكل وحدة تنظيمية (مؤكد/اعتذار/قائمة انتظار).',
                CATEGORY_ORDER[3], 'chart',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('status', 'الحالة', NOMINATION_STATUSES)]),
    _definition('apologies', 'الاعتذارات والاستبدال',
                'طلبات الاعتذار والاستبدال مع النوع والسبب والبديل وحالة الاعتماد.',
                CATEGORY_ORDER[3], 'alert',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('type', 'النوع', APOLOGY_TYPES),
                 _select('status', 'الحالة', APPROVAL_STATUSES)]),
    _definition('delegations', 'تفويضات الترشيح',
                'تفويض الترشيح بين الوحدات لأحداث معينة مع العدد وآخر موعد والحالة.',
                CATEGORY_ORDER[3], 'users',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('status', 'الحالة', DELEGATION_STATUSES)]),
    _definition('attendance', 'سجل الحضور التفصيلي',
                'سجلات الحضور اليومية لكل متدرب مع الحالة والساعات الفعلية؛ التسجيل نافذ فور الحفظ.',
                CATEGORY_ORDER[4], 'clipboard',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('centerId', 'المركز', 'centers'),
                 _select('status', 'الحالة', ATTENDANCE_STATUSES), FROM_DATE, TO_DATE]),
    _definition('attendance-summary', 'ملخص حضور المتدربين',
                'إجمالي أيام الحضور والغياب ونسبة الحضور لكل متدرب.',
                CATEGORY_ORDER[4], 'chart',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'), FROM_DATE, TO_DATE]),
    _definition('attendance-by-day', 'الحضور حسب اليوم',
                'أعداد الحاضرين والغائبين ونسبة الحضور لكل يوم تدريبي.',
                CATEGORY_ORDER[4], 'calendar',
                [_lookup('eventId', 'الحدث', 'events'), FROM_DATE, TO_DATE]),
    _definition('absences', 'الغياب',
                'حالات الغياب فقط مع بيانات المتدرب والوحدة والتاريخ.',
                CATEGORY_ORDER[4], 'alert',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'), FROM_DATE, TO_DATE]),
    _definition('results', 'نتائج التدريب',
                'النتائج النهائية للمتدربين مع نسبة الحضور والدرجة والنتيجة وحالة الاعتماد.',
                CATEGORY_ORDER[5], 'award',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('status', 'النتيجة', RESULT_STATUSES), FROM_DATE, TO_DATE]),
    _definition('test-scores', 'درجات الاختبارات',
                'درجات المتدربين في الاختبارات مع نوع الاختبار والمحاولة والدرجة القصوى.',
                CATEGORY_ORDER[5], 'clipboard',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('testType', 'نوع الاختبار', TEST_TYPES)]),
    _definition('certificates', 'الشهادات الصادرة',
                'الشهادات الصادرة للمتدربين مع النوع والفترة والساعات وتاريخ الإصدار.',
                CATEGORY_ORDER[5], 'award',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('type', 'نوع الشهادة', CERTIFICATE_TYPES), FROM_DATE, TO_DATE]),
    _definition('results-summary', 'ملخص النتائج',
                'أعداد الناجحين والراسبين ومتوسط الدرجات ونسب الحضور لكل حدث.',
                CATEGORY_ORDER[5], 'chart',
                [_lookup('eventId', 'الحدث', 'events')]),
    _definition('attendance-results', 'الحضور ونتائج التدريب',
                'البرامج والأحداث والمجموعات وأعداد المرشحين والحاضرين والمجتازين وغير المجتازين '
                'والمتخلفين عن الحضور ونسب الحضور والاجتياز وتفاصيل نتائج كل متدرب. '
                'عند اختيار مجموعة محددة تُعرض تفاصيل نتائج كل متدرب.',
                MAIN_CATEGORY, 'award',
                [_lookup('programId', 'البرنامج', 'programs'), _lookup('eventId', 'الحدث', 'events'),
                 _lookup('groupId', 'المجموعة', 'groups'), FROM_DATE, TO_DATE,
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _select('attendanceStatus', 'حالة الحضور', ATTENDANCE_STATUSES),
                 _select('status', 'النتيجة', RESULT_STATUSES)]),
    _definition('employee-training-record', 'السجل التدريبي للعاملين',
                'رقم الملف والاسم والوحدة والوظيفة والبرامج التي حصل عليها الموظف والجهات المنفذة '
                'والتواريخ والساعات والنتائج والشهادات ومصدر التدريب (منظم أو فردي).',
                MAIN_CATEGORY, 'usercheck',
                [_text('fileNumber', 'الموظف (رقم الملف)'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _lookup('jobTitleId', 'الوظيفة', 'jobTitles'),
                 _lookup('programId', 'البرنامج', 'programs'),
                 _lookup('categoryId', 'التصنيف', 'categories'),
                 FROM_DATE, TO_DATE,
                 _select('source', 'مصدر التدريب', TRAINING_SOURCES),
                 _select('status', 'النتيجة', RESULT_STATUSES)]),
    _definition('evaluations', 'ردود الاستبيانات',
                'ردود استبيانات التقييم مع النوع والحدث والمقيّم ومتوسط الدرجة.',
                CATEGORY_ORDER[6], 'award',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('type', 'نوع الاستبيان', EVALUATION_TYPES), FROM_DATE, TO_DATE]),
    _definition('evaluation-summary', 'نتائج استبيانات جودة التدريب',
                'نتائج استطلاعات الرأي عن البرامج والمدربين والجهات والتجهيزات وأثر التدريب '
                'وأعداد المستجيبين ونسب الاستجابة ومتوسطات التقييم ونتائج الأسئلة والملاحظات.',
                MAIN_CATEGORY, 'award',
                [FROM_DATE, TO_DATE, _lookup('programId', 'البرنامج', 'programs'),
                 _select('type', 'نوع الاستبيان', EVALUATION_TYPES),
                 _lookup('templateId', 'النموذج', 'templates'),
                 _lookup('trainerId', 'المدرب', 'trainers'),
                 _lookup('providerId', 'الجهة', 'providers'),
                 _lookup('centerId', 'المركز', 'centers'), _lookup('eventId', 'الحدث', 'events')]),
    _definition('trainers', 'المدربون',
                'سجل المدربين مع الوظيفة والخبرة والمؤهل وتواريخ الاعتماد والحالة.',
                CATEGORY_ORDER[7], 'usercheck',
                [_select('status', 'الحالة', TRAINER_STATUSES)]),
    _definition('trainer-load', 'أحمال المدربين',
                'عدد التكليفات والساعات المحتسبة لكل مدرب خلال الفترة.',
                CATEGORY_ORDER[7], 'chart', [FROM_DATE, TO_DATE]),
    _definition('halls', 'القاعات',
                'قاعات التدريب مع المركز والنوع والسعة والحالة وتهيئة ذوي الإعاقة.',
                CATEGORY_ORDER[7], 'door',
                [_lookup('centerId', 'المركز', 'centers'),
                 _select('hallType', 'النوع', HALL_TYPES),
                 _select('status', 'الحالة', HALL_STATUSES)]),
    _definition('equipment', 'تجهيزات مراكز التدريب',
                'المراكز والقاعات وأنواع التجهيزات ومواقعها والكميات الإجمالية والصالحة للاستخدام '
                'ونوع الإتاحة وحالة التجهيزات مع إجماليات لكل مركز وقاعة.',
                MAIN_CATEGORY, 'monitor',
                [_lookup('centerId', 'المركز', 'centers'),
                 _lookup('governorateId', 'المحافظة', 'governorates'),
                 _lookup('hallId', 'القاعة', 'halls'),
                 _lookup('equipmentTypeId', 'نوع التجهيز', 'equipmentTypes'),
                 _select('placement', 'الموقع', PLACEMENT_TYPES),
                 _select('status', 'الحالة', EQUIPMENT_STATUSES)],
                totals=['الكمية الإجمالية', 'الكمية الصالحة']),
    _definition('providers', 'الجهات الخارجية',
                'الجهات الخارجية المتعاقد معها مع النوع وبيانات التواصل والحالة.',
                CATEGORY_ORDER[7], 'briefcase',
                [_lookup('entityType', 'النوع', 'entityTypes'),
                 _select('status', 'الحالة', ENTITY_STATUSES)]),
    _definition('costs', 'بنود التكاليف',
                'بنود تكاليف الأحداث مع جهة التحمل والكمية والتكلفة التقديرية والفعلية.',
                CATEGORY_ORDER[8], 'chart',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('programId', 'البرنامج', 'programs'), FROM_DATE, TO_DATE]),
    _definition('costs-summary', 'تكاليف التدريب',
                'البرامج والأحداث وجهات التنفيذ والتكاليف التقديرية والفعلية حسب البنود '
                'ومكافآت المدربين والمنسقين وفروق التكاليف ومتوسط تكلفة المتدرب الذي استكمل التدريب. '
                'عند اختيار بند تكلفة تُعرض بنود التكاليف التفصيلية.',
                MAIN_CATEGORY, 'chart',
                [_lookup('year', 'السنة', 'years'), FROM_DATE, TO_DATE,
                 _lookup('programId', 'البرنامج', 'programs'), _lookup('eventId', 'الحدث', 'events'),
                 _select('deliveryType', 'نوع التنفيذ', DELIVERY_TYPES),
                 _text('entity', 'الجهة'), _select('costItem', 'بند التكلفة', COST_ITEMS)],
                totals=['التكلفة التقديرية', 'التكلفة الفعلية', 'أتعاب المدربين',
                        'مكافآت المنسقين', 'الفرق']),
    _definition('costs-by-entity', 'التكاليف حسب جهة التحمل',
                'تجميع التكاليف التقديرية والفعلية حسب جهة التحمل.',
                CATEGORY_ORDER[8], 'chart', [FROM_DATE, TO_DATE]),
    _definition('reward-statements', 'بيانات استحقاق المدربين والمنسقين',
                'بيانات الاستحقاقات الشهرية المحفوظة لكل مدرب أو منسق وقيمة الاستحقاق وحالة الاعتماد.',
                CATEGORY_ORDER[8], 'chart',
                [_select('category', 'الفئة', REWARD_CATEGORIES),
                 _select('status', 'الحالة', REWARD_STATUSES),
                 _text('year', 'السنة'), _select('month', 'الشهر', MONTHS)]),
    _definition('sap-transfers', 'عمليات الترحيل إلى SAP',
                'سجل ترحيل نتائج التدريب والتسجيلات الفردية إلى SAP مع المصدر والحالة وعدد المحاولات ونص الخطأ.',
                CATEGORY_ORDER[9], 'link',
                [_select('status', 'الحالة', _opts(('Pending', 'معلّق'), ('Sent', 'مرسل'), ('Failed', 'فشل'))),
                 _select('source', 'المصدر', _opts(('Result', 'نتيجة تدريب'), ('Registration', 'تسجيل فردي'))),
                 _text('search', 'الموظف أو البرنامج'), FROM_DATE, TO_DATE]),
    # ===== NEW REPORTS FROM EXCEL TEMPLATES =====
    _definition('program-attendees', 'كشف أسماء البرنامج',
                'قائمة بأسماء المتدربين في البرنامج مع الرقم الوظيفي والوظيفة والجهة والبريد الإلكتروني.',
                CATEGORY_ORDER[2], 'usercheck',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('groupId', 'المجموعة', 'groups'),
                 _select('status', 'حالة الترشيح', NOMINATION_STATUSES)]),
    _definition('candidates-list', 'قاعدة بيانات المرشحين',
                'بيانات المرشحين مع الوظيفة والجهة والمؤهل وتاريخ التعيين والبريد. الفترة حسب تاريخ الترشيح.',
                CATEGORY_ORDER[3], 'usercheck',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _select('status', 'الحالة', NOMINATION_STATUSES), FROM_DATE, TO_DATE]),
    _definition('attendance-in-out', 'سجل الحضور والانصراف',
                'سجل تفصيلي لحضور وانصراف المتدربين يومياً مع أوقات الحضور والانصراف والساعات الفعلية.',
                CATEGORY_ORDER[4], 'clipboard',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('groupId', 'المجموعة', 'groups'),
                 _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 FROM_DATE, TO_DATE]),
    _definition('evaluations-detailed', 'إجابات استبيانات التقييم',
                'إجابات الأسئلة حسب الإصدار المحفوظ والمجموعة ورقم الاستمارة، دون أسماء المستجيبين.',
                CATEGORY_ORDER[6], 'award',
                [_lookup('eventId', 'الحدث', 'events'),
                 _select('type', 'نوع الاستبيان', EVALUATION_TYPES), FROM_DATE, TO_DATE]),
    _definition('lecturer-disbursement', 'استحقاقات المحاضرين',
                'بيان للمراجعة قبل صرف المحاضرين: الاستحقاقات الشهرية المحفوظة وحالة اعتمادها، وليس إثبات صرف. فلتر الحدث يختار المستحقين ويظل المبلغ إجمالي الشهر، والفترة تحدد أشهر الاستحقاق.',
                CATEGORY_ORDER[8], 'chart',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('programId', 'البرنامج', 'programs'),
                 FROM_DATE, TO_DATE, _select('status', 'حالة البيان', REWARD_STATUSES)]),
    _definition('supervision-disbursement', 'استحقاقات الإشراف',
                'بيان للمراجعة قبل صرف الإشراف: الاستحقاقات الشهرية المحفوظة وحالة اعتمادها، وليس إثبات صرف. فلتر الحدث يختار المستحقين ويظل المبلغ إجمالي الشهر، والفترة تحدد أشهر الاستحقاق.',
                CATEGORY_ORDER[8], 'chart',
                [_lookup('eventId', 'الحدث', 'events'),
                 _lookup('programId', 'البرنامج', 'programs'),
                 FROM_DATE, TO_DATE, _select('status', 'حالة البيان', REWARD_STATUSES)]),
    _definition('training-inquiry', 'الاستعلام عن التدريب',
                'استعلام بيانات الموظف التدريبية: الرقم الوظيفي والاسم والجهة والوظيفة والبرنامج والجهة المنفذة والنوع والتاريخ والساعات والنتيجة.',
                CATEGORY_ORDER[10], 'filter',
                [_text('fileNumber', 'رقم الملف'), _lookup('orgUnitCode', 'الوحدة التنظيمية', 'orgUnits'),
                 _lookup('jobTitleId', 'الوظيفة', 'jobTitles'), _lookup('programId', 'البرنامج', 'programs'),
                 FROM_DATE, TO_DATE, _select('source', 'مصدر التدريب', TRAINING_SOURCES),
                 _select('status', 'النتيجة', RESULT_STATUSES)]),
    _definition('monthly-supervision', 'كشف الإشراف الشهري على البرامج',
                'اختر السنة والشهر لعرض أيام وساعات الإشراف المنفذة فعليًا داخل الشهر.',
                CATEGORY_ORDER[8], 'chart',
                [_lookup('year', 'السنة', 'years'), _select('month', 'الشهر', MONTHS),
                 _lookup('programId', 'البرنامج', 'programs'), _lookup('eventId', 'الحدث', 'events'),
                 _lookup('orgUnitCode', 'الوحدة المستهدفة', 'orgUnits')]),
    _definition('info-center-statement', 'بيان مركز المعلومات',
                'ملخص الأحداث والبرامج والسعات والترشيحات المؤكدة والتكاليف؛ المجموعات الملغاة مستبعدة من السعات.',
                CATEGORY_ORDER[10], 'chart',
                [_lookup('year', 'السنة', 'years'), FROM_DATE, TO_DATE,
                 _lookup('programId', 'البرنامج', 'programs'), _lookup('eventId', 'الحدث', 'events')]),
]


def format_cell(value):
    if value is None:
        return '—'
    if isinstance(value, bool):
        return 'نعم' if value else 'لا'
    if isinstance(value, datetime):
        return format_html('<bdi dir="ltr">{}</bdi>', value.strftime('%Y-%m-%d %H:%M'))
    if isinstance(value, date):
        return format_html('<bdi dir="ltr">{}</bdi>', value.strftime('%Y-%m-%d'))
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f')
    if isinstance(value, float):
        text = f'{value:.2f}'.rstrip('0').rstrip('.')
        return text or '0'
    text = str(value).strip()
    return text or '—'


def format_export(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'نعم' if value else 'لا'
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f')
    if isinstance(value, float):
        return f'{value:.2f}'.rstrip('0').rstrip('.') or '0'
    return str(value)


def is_wide(columns):
    return len(columns) > 5


def report_totals(report, rows):
    """يجمع الأعمدة الرقمية المعلنة في إجمالي التقرير عبر كل الصفوف (لا الصفحة فقط)."""
    keys = report.get('totals') or []
    if not keys or not rows:
        return None
    totals = {}
    for key in keys:
        accumulator = Decimal('0')
        found = False
        for row in rows:
            value = row.get(key)
            if isinstance(value, bool) or value is None:
                continue
            if isinstance(value, (int, float, Decimal)):
                accumulator += Decimal(str(value))
                found = True
        totals[key] = accumulator if found else None
    return totals


_DEFINITIONS_BY_KEY = {definition['key']: definition for definition in REPORT_DEFINITIONS}


def definition(kind):
    return _DEFINITIONS_BY_KEY.get((kind or '').strip().lower())


def categories():
    """Group the catalog once per report, keeping primary reports first."""
    primary_keys = set(MAIN_ORDER)
    groups = [{
        'name': MAIN_CATEGORY,
        'reports': [_DEFINITIONS_BY_KEY[key] for key in MAIN_ORDER],
    }]
    for name in CATEGORY_ORDER:
        reports = [report for report in REPORT_DEFINITIONS
                   if report['category'] == name and report['key'] not in primary_keys]
        if reports:
            groups.append({'name': name, 'reports': reports})
    return groups
