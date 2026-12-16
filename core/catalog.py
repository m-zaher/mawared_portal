"""سجل موحّد لتطبيقات بوابة الإدارة وخدمات العاملين.

هذا الملف هو المصدر الوحيد للتطبيقات والخدمات التي تظهر في الرئيسية ومركز
التطبيقات ودليل الخدمات، حتى لا تتكرر القوائم في أكثر من شاشة.
"""

PORTAL_APPS = [
    {
        'code': 'training', 'name_ar': 'التدريب', 'name_en': 'Training',
        'description': 'البرامج والخطط والأحداث والترشيح والنتائج والتقارير التدريبية.',
        'icon': 'cap', 'status': 'available',
        'unit_name': 'قطاع التدريب', 'url_name': 'training:dashboard',
        'module': 'training', 'capability': 'training.view',
    },
    {
        'code': 'system-admin', 'name_ar': 'إدارة النظام', 'name_en': 'System Administration',
        'description': 'مركز التحكم العام في المستخدمين والإعدادات والتدقيق والبيانات الجغرافية والتكامل وقوالب الإشعارات.',
        'icon': 'shield', 'status': 'available',
        'unit_name': 'إدارة المنصة', 'url_name': 'core:system_home',
        'module': 'system-admin', 'capability': 'system.admin.manage',
    },
    {
        'code': 'leaves', 'name_ar': 'الإجازات', 'name_en': 'Leaves',
        'description': 'طلبات الإجازات والأذونات وأرصدتها ومسار اعتمادها.',
        'icon': 'calendar', 'status': 'soon',
        'unit_name': 'شئون العاملين', 'url_name': '', 'module': '', 'capability': '',
    },
    {
        'code': 'annual-reports', 'name_ar': 'التقارير السنوية', 'name_en': 'Annual Reports',
        'description': 'إعداد التقارير السنوية ومؤشرات الأداء واللوحات التحليلية.',
        'icon': 'chart', 'status': 'soon',
        'unit_name': 'شئون العاملين', 'url_name': '', 'module': '', 'capability': '',
    },
    {
        'code': 'grievances-actions', 'name_ar': 'تظلمات الإجراءات', 'name_en': 'Procedures Grievances',
        'description': 'تقديم تظلمات الإجراءات ومتابعة دراستها والبت فيها.',
        'icon': 'scale', 'status': 'soon',
        'unit_name': 'شئون العاملين', 'url_name': '', 'module': '', 'capability': '',
    },
    {
        'code': 'grievances-annual', 'name_ar': 'تظلمات التقرير السنوي', 'name_en': 'Annual Report Grievances',
        'description': 'تقديم الاعتراضات على التقرير السنوي ومتابعة نتائجها.',
        'icon': 'scale', 'status': 'soon',
        'unit_name': 'شئون العاملين', 'url_name': '', 'module': '', 'capability': '',
    },
    {
        'code': 'loans', 'name_ar': 'السلفيات', 'name_en': 'Loans',
        'description': 'طلبات السلف واعتمادها ومتابعة الاستقطاع.',
        'icon': 'wallet', 'status': 'soon',
        'unit_name': 'خدمات العاملين', 'url_name': '', 'module': '', 'capability': '',
    },
    {
        'code': 'grants', 'name_ar': 'الإعانات', 'name_en': 'Grants',
        'description': 'طلبات الإعانات واعتمادها ومتابعة صرفها.',
        'icon': 'award', 'status': 'soon',
        'unit_name': 'خدمات العاملين', 'url_name': '', 'module': '', 'capability': '',
    },
    {
        'code': 'recruitment', 'name_ar': 'التوظيف', 'name_en': 'Recruitment',
        'description': 'إعلانات الوظائف وطلبات التقدم وفحص الأهلية ولجان الاختبار.',
        'icon': 'briefcase', 'status': 'soon',
        'unit_name': 'التطوير المؤسسى', 'url_name': '', 'module': '', 'capability': '',
    },
]

SERVICE_CATEGORIES = [
    {'code': 'leaves', 'label': 'الإجازات والأذونات', 'icon': 'calendar'},
    {'code': 'finance', 'label': 'السلف والإعانات', 'icon': 'wallet'},
    {'code': 'career', 'label': 'التوظيف والترقي الوظيفي', 'icon': 'briefcase'},
    {'code': 'training', 'label': 'التدريب والتطوير', 'icon': 'cap'},
    {'code': 'grievances', 'label': 'التظلمات والشكاوى', 'icon': 'scale'},
    {'code': 'records', 'label': 'البيانات والخدمات الوظيفية', 'icon': 'file'},
    {'code': 'other', 'label': 'خدمات أخرى', 'icon': 'grid'},
]

# دليل خدمات العاملين — القائمة المعتمدة فقط؛ البطاقات غير المتاحة تظهر «قيد التطوير»
# في الواجهة فقط وبدون ربط بصفحات أو وظائف خلفية.
SERVICES = [
    {'code': 'LEAVE_REQUEST', 'name_ar': 'طلب إجازة', 'description': 'تقديم طلب إجازة (سنوية/عارضة/مرضية) ومتابعة اعتماده.',
     'icon': 'calendar', 'category': 'leaves', 'app_code': 'leaves', 'url_name': '', 'status': 'wip'},
    {'code': 'LOAN_REQUEST', 'name_ar': 'طلب سلفة', 'description': 'التقدم بطلب سلفة وتحديد عدد الأقساط.',
     'icon': 'wallet', 'category': 'finance', 'app_code': 'loans', 'url_name': '', 'status': 'wip'},
    {'code': 'GRANT_REQUEST', 'name_ar': 'طلب إعانة', 'description': 'طلب إعانة زواج أو مولود أو وفاة أو علاج.',
     'icon': 'wallet', 'category': 'finance', 'app_code': 'loans', 'url_name': '', 'status': 'wip'},
    {'code': 'JOB_APPLICATION', 'name_ar': 'التقدم على إعلان شغل وظيفة', 'description': 'التقديم على إعلانات الوظائف الداخلية المعلنة.',
     'icon': 'briefcase', 'category': 'career', 'app_code': 'recruitment', 'url_name': '', 'status': 'wip'},
    {'code': 'TRAVEL_BOOKING', 'name_ar': 'حجز المصايف', 'description': 'حجز مصاريف الانتقالات والمأمورية عبر النظام المالي.',
     'icon': 'pin', 'category': 'finance', 'app_code': 'loans', 'url_name': '', 'status': 'wip'},
    {'code': 'TAWASEL_ACCESS', 'name_ar': 'الدخول على تواصل', 'description': 'الوصول إلى نظام التواصل الداخلي للمنشأة.',
     'icon': 'globe', 'category': 'other', 'app_code': '', 'url_name': '', 'status': 'wip'},
    {'code': 'ANNUAL_REPORT_GRIEVANCE', 'name_ar': 'التظلم على التقارير السنوية', 'description': 'تقديم اعتراض على التقرير السنوي ومتابعة البت فيه.',
     'icon': 'chart', 'category': 'grievances', 'app_code': 'grievances', 'url_name': '', 'status': 'wip'},
    {'code': 'DATA_UPDATE_FAMILY', 'name_ar': 'تحديث البيانات الشخصية والعائلية', 'description': 'تحديث بياناتك الشخصية وحالة أسرتك من ملفك الوظيفي.',
     'icon': 'edit', 'category': 'records', 'app_code': '', 'url_name': 'core:profile', 'status': 'available'},
    {'code': 'DISCIPLINARY_GRIEVANCE', 'name_ar': 'التظلم على قسيمة جزاء', 'description': 'الاعتراض على جزاء إداري صادر بحقي ومتابعة مراجعته.',
     'icon': 'scale', 'category': 'grievances', 'app_code': 'grievances', 'url_name': '', 'status': 'wip'},
    {'code': 'HEALTH_INSURANCE_CERT', 'name_ar': 'طلب كشف بعيادة التأمين الصحي', 'description': 'طلب كشف حساب من بعيادة التأمين الصحي.',
     'icon': 'shield', 'category': 'records', 'app_code': 'leaves', 'url_name': '', 'status': 'wip'},
    {'code': 'HEALTH_CLINIC_BOOKING', 'name_ar': 'حجز موعد بعيادة الرعاية الصحية', 'description': 'حجز موعد الكشف بالعيادة الصحية الداخلية.',
     'icon': 'calendar', 'category': 'records', 'app_code': 'leaves', 'url_name': '', 'status': 'wip'},
    {'code': 'EMPLOYMENT_STATUS_CERT', 'name_ar': 'طلب استخراج بيان حالة وظيفية', 'description': 'طلب بيان بالحالة الوظيفية معتمد من شئون العاملين.',
     'icon': 'file', 'category': 'records', 'app_code': 'leaves', 'url_name': '', 'status': 'wip'},
    {'code': 'DISCIPLINARY_RECORD_CERT', 'name_ar': 'طلب استخراج صحيفة جزاءات', 'description': 'طلب صحيفة بالجزاءات الإدارية الصادرة على الموظف.',
     'icon': 'file', 'category': 'records', 'app_code': 'leaves', 'url_name': '', 'status': 'wip'},
    {'code': 'SALARY_BREAKDOWN_CERT', 'name_ar': 'طلب استخراج مفردات مرتب', 'description': 'طلب كشف مفردات المرتب والتعويضات.',
     'icon': 'wallet', 'category': 'finance', 'app_code': 'loans', 'url_name': '', 'status': 'wip'},
]

EXTRA_SERVICE_CARDS = [
    {'code': 'profile', 'name_ar': 'ملفي الوظيفي', 'description': 'بياناتك الوظيفية والمؤهل والخبرات المسجلة.',
     'icon': 'user', 'status': 'available', 'url_name': 'core:profile', 'kind': 'البوابة'},
    {'code': 'services', 'name_ar': 'دليل الخدمات الإلكترونية', 'description': 'كل الخدمات المتاحة لك مرتبة حسب التصنيف.',
     'icon': 'grid', 'status': 'available', 'url_name': 'selfservice:services', 'kind': 'البوابة'},
    {'code': 'policies', 'name_ar': 'اللوائح والسياسات', 'description': 'لوائح العمل والجزاءات وسياسات الخدمات.',
     'icon': 'book', 'status': 'soon', 'url_name': '', 'kind': 'قريبًا'},
    {'code': 'faq', 'name_ar': 'الأسئلة الشائعة', 'description': 'استفسارات العاملين الأكثر تكرارًا وطرق التعامل معها.',
     'icon': 'alert', 'status': 'soon', 'url_name': '', 'kind': 'قريبًا'},
]


def category_label(code: str) -> str:
    return next((item['label'] for item in SERVICE_CATEGORIES if item['code'] == code), 'خدمات أخرى')


def service_status_label(status: str) -> str:
    return {'available': 'متاحة', 'suspended': 'متوقفة مؤقتًا', 'wip': 'قيد التطوير', 'soon': 'قريبًا'}.get(status, 'قريبًا')
