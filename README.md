# موارد+ | بوابة الموارد البشرية

> منصة رقمية متكاملة لدورة التدريب بالكامل — من تحديد الاحتياج حتى إصدار الشهادات وترحيل النتائج إلى SAP — مبنية بـ **Django 6.1** وواجهة **RTL عربية** بالكامل.

---

## 📋 المحتويات

1. [نظرة عامة](#-نظرة-عامة)
2. [المعمارية العامة](#-المعمارية-العامة)
3. [سير العمل الكامل للنظام](#-سير-العمل-الكامل)
4. [تكامل SAP ومحاكاة OData](#-تكامل-sap-ومحاكاة-odata)
5. [هيكل المشروع وتنظيم الأكواد](#-هيكل-المشروع-وتنظيم-الأكواد)
6. [التشغيل من الصفر](#-التشغيل-من-الصفر)
7. [متغيرات البيئة](#-متغيرات-البيئة)
8. [أوامر الإدارة](#-أوامر-الإدارة)
9. [خريطة المسارات](#-خريطة-المسارات)
10. [الأدوار والصلاحيات](#-الأدوار-والصلاحيات)

---

## 🎯 نظرة عامة

«موارد+» بوابة مؤسسية تغطي دورة تدريب الموظف من الطرف للطرف:

| المرحلة | الوصف |
|---|---|
| **الاحتياجات** | استطلاعات احتياجات تدريبية على مستوى الوحدات والسنوات |
| **الخطة** | تحويل الاحتياجات المعتمدة إلى خطة سنوية ببنود مبرمجة |
| **البرامج** | كتالوج برامج تدريبية بمعايير اجتياز (حضور / اختبارات / وزنين) |
| **الأحداث** | جدولة الفعاليات: قاعات، مدربون، منسقون، وحدات مستهدفة |
| **المجموعات** | تشكيل مجموعات بسعات وتواريخ وموارد محددة |
| **الترشيحات** | ترشيح الموظفين من وحداتهم مع اعتذار وتفويض وآجال |
| **التنفيذ** | حضور يومي، اختبارات، درجات، استبيانات ورقية ممسوحة |
| **النتائج** | احتساب آلي للنتائج، مراجعة، واعتماد |
| **الشهادات** | إصدار شهادات PDF معتمدة برمز تحقق QR |
| **الترحيل** | إرسال النتائج المعتمدة إلى SAP عبر OData |

بالإضافة إلى: **طلبات الخدمة الذاتية** (إجازات، خطابات، شهادات راتب) مع دورة موافقات، و**مركز مهام** موحد، و**لوحة تحكم** مؤشرات، و**سجل تدقيق** كامل لكل عملية.

---

## 🏗️ المعمارية العامة

```mermaid
flowchart TB
    subgraph Clients["المستخدمون"]
        EMP["موظف / متدرب"]
        HR["أخصائي موارد بشرية"]
        MGR["مدير مباشر"]
        ADM["مدير النظام"]
    end

    subgraph Portal["ماوارد+ — Django Portal"]
        MW["Middleware:<br/>Auth · Permissions · CSP · Audit"]
        APPS["Applications:<br/>accounts · core · training<br/>selfservice · workflow · sap"]
        DB[("SQL Server<br/>MSSQL")]
    end

    subgraph SAPSide["جانب SAP"]
        SIM["sap_service<br/>محاكاة OData V2<br/>(بيئة تطوير)"]
        REAL["SAP Gateway حقيقي<br/>ZHR_MAWARED_SRV<br/>(إنتاج)"]
    end

    EMP & HR & MGR & ADM -->|HTTPS| MW
    MW --> APPS --> DB
    APPS -->|"OData V2 / Basic Auth<br/>قراءة: موظفون، هيكل، وظائف، مدربون<br/>كتابة: نتائج معتمدة"| SIM
    APPS -.->|"نفس العقد بالظبط"| REAL
```

### مبادئ التصميم

- **Monolith معياري (Modular Monolith):** كل نطاق عمل تطبيق Django مستقل بحدوده ونماذجه وواجهاته، مع تكامل داخلي نظيف.
- **الصلاحيات على مستوى الاستعلام (Query-level ACL):** كل view يمر عبر `CapabilityRequiredMixin` + دوال نطاق مثل `accessible_groups()` و`scoped_events()` — المنع افتراضيًا حتى لو توصل المستخدم للرابط مباشرة.
- **العزل عن SAP عبر HTTP فقط:** البوابة لا تعرف شيئًا عن قاعدة بيانات SAP — تتكلم OData V2 عبر HTTP/HTTPS، فيعمل النظام كاملًا مع المحاكاة أو النظام الحقيقي دون تعديل سطر واحد.
- **واجهة موحدة (Design System):** كل الشاشات تستخدم `base.html` + مكونات `ana-card`, `dtable`, `dtoolbar`, `modal` — سلوك الجداول والبحث والتصدير موحد عبر `static/js/table.js`.

---

## 🔄 سير العمل الكامل

### 1) دورة التدريب الرئيسية

```
┌─────────────┐   ┌─────────────┐   ┌─────────────┐   ┌─────────────┐
│  الاحتياجات  │──▶│  الخطة السنوية│──▶│   البرامج   │──▶│   الأحداث   │
│ NeedsSurvey │   │ TrainingPlan │   │ TrainingProgram│ │ TrainingEvent│
└─────────────┘   └─────────────┘   └─────────────┘   └──────┬──────┘
                                                            │
┌─────────────┐   ┌─────────────┐   ┌─────────────┐          │
│  الشهادات    │◀──│   النتائج    │◀──│  التنفيذ     │◀─────────┘
│ Certificate │   │ TrainingResult│ │ حضور+اختبارات │   EventGroup
└──────┬──────┘   └──────┬──────┘   │  + استبيانات  │
       │                 │          └─────────────┘
       ▼                 ▼
  PDF + QR          SAP OData
  تحقق عام         (نتائج معتمدة)
```

### 2) حالة الحدث (State Machine)

```
Draft ──▶ Planned ──▶ InProgress ──▶ PendingResults ──▶ Completed
  │           │            │               │
  │           │            │               └──▶ (إرجاع للنتائج) ──▶ Planned
  │           │            └──▶ Cancelled
  └───────────┴──▶ Cancelled (في أي مرحلة قبل الاكتمال)
```

كل انتقال حالة يُسجَّل في **سجل التدقيق** مع الفاعل والسبب والوقت.

### 3) دورة النتيجة والاعتماد

```
درجات تُدخل ──▶ احتساب تلقائي (calculate_group_results)
     │
     ▼
نتائج «قيد المراجعة» ──▶ مراجعة من المخوّل ──▶ «معتمدة»
     │                                          │
     └── إرجاع بسبب ──▶ تعديل الدرجات ──▶ إعادة إرسال
                                              │
                                              ▼
                                    إرسال SAP (SapTransferLog)
                                    + إصدار شهادات PDF
```

### 4) البنية التنظيمية للحدث الواحد

```
TrainingEvent (حدث)
   ├── TrainingProgram (برنامج + طريقة اجتياز)
   ├── EventGroup[] (مجموعات: سعة، تواريخ، قاعة، مدربون، منسقون)
   │      ├── Nomination[] (مرشحون مؤكدون)
   │      ├── AssessmentTest[] (اختبارات)
   │      │      └── AssessmentScore[] (درجات لكل مرشح)
   │      ├── AttendanceRecord[] (حضور يومي)
   │      ├── TrainingResult[] (نتيجة نهائية لكل موظف)
   │      └── Certificate[] (شهادات PDF)
   └── EvaluationPaperForm[] (استمارات استبيانات ممسوحة)
```

---

## 🔌 تكامل SAP ومحاكاة OData

### الفكرة

البوابة لا تتكلم مع SAP مباشرة — بل عبر **طبقة OData V2 قياسية** فوق HTTP:

```
┌──────────────────────┐         ┌─────────────────────────┐
│   ماوارد+ (Django)   │ OData V2│  sap_service (محاكاة)   │
│  sap/client.py       │────────▶│  أو SAP Gateway حقيقي  │
│                      │  Basic  │  /sap/opu/odata/sap/    │
│  SAP_BASE_URL ───────┼────────▶│  ZHR_MAWARED_SRV        │
└──────────────────────┘  Auth   └─────────────────────────┘
```

- **نفس العقد في البيئتين:** مسارات `/OrgUnits`, `/Employees`, `/Jobs`, `/Trainers`, `/Coordinators`, `/TrainingResults` — المحاكاة تطبق سلوك SAP الحقيقي حرفيًا (غلاف `{"d": ...}`، تواريخ `/Date(ms)/`، أخطاء OData، CSRF على الكتابة، `sap-client` Mandant).
- **الانتقال للإنتاج = تغيير `.env` فقط:** تحديث `SAP_BASE_URL` وبيانات الاعتماد — صفر تعديل كود.
- **سجل تدقيق مزدوج:** كل استدعاء يسجل في `SapSyncLog` (اتجاه Inbound/Outbound، الحالة، المدة، الخطأ).

### المحاكاة (`sap_service`)

خدمة Python مستقلة تمامًا (في مستودع الحل الأب `../sap_service`) تحاكي SAP Gateway:

```powershell
python -m sap_service   # تعمل على http://127.0.0.1:8100
```

- بياناتها من ملفات JSON في `sap_service/dataset/` (موظفون، هيكل تنظيمي، مؤهلات، أرصدة إجازات، مدربون، منسقون).
- تحاكي أعطال الشبكة عبر ترويسة `X-Sap-Simulate: slow|timeout|error` — مثالية لاختبار الصمود.
- auth: Basic Auth + إلزام `sap-client`.

### العمليات المتكاملة

| الاتجاه | البيانات | المسار |
|---|---|---|
| **قراءة (Inbound)** | وحدات تنظيمية، موظفون، وظائف، مدربون، مؤهلات، أرصدة إجازات | `/integration/sap/directory/*` + مزامنة `sync_sap` |
| **كتابة (Outbound)** | نتائج تدريب معتمدة | `send_results()` → `/TrainingResults` |

---

## 📁 هيكل المشروع وتنظيم الأكواد

```
mawared_portal/
├── manage.py                  # نقطة دخول Django
├── requirements.txt           # 50 اعتماد مثبّتة (pip freeze)
├── .env                       # متغيرات البيئة (غير متتبعة)
│
├── config/                    # الإعدادات والروابط الجذرية
│   ├── settings.py            # كل الإعدادات + قراءة .env
│   └── urls.py                # تجميع مسارات التطبيقات
│
├── accounts/                  # الهوية والصلاحيات
│   ├── models.py              # User, Employee, OrgUnit, Role, AppModule
│   ├── permissions.py         # القدرات (Caps) + تعيين الأدوار
│   └── views.py               # دخول، مستخدمون، أدوار، ملفات
│
├── core/                      # البنية المشتركة
│   ├── models.py              # إعلانات، إشعارات، مراجع، إعدادات، تدقيق
│   ├── middleware.py          # CSP/security headers + context
│   ├── pdf.py                 # محرك PDF (شهادات، تقارير) — Arabic RTL
│   ├── table.py / catalog.py  # جداول موحدة + تعريفات الشاشات
│   ├── modals.py              # نماذج منبثقة ?modal=1 → JSON {ok,redirect}
│   └── management/commands/seed.py   # تهيئة كاملة للنظام
│
├── training/                  # قلب النظام — أكبر تطبيق (54 نموذج)
│   ├── models.py              # كل كيانات التدريب (انظر البنية أعلاه)
│   ├── access.py              # دوال النطاق والصلاحيات المخصصة
│   ├── views/                 # 12 وحدة عرض متخصصة:
│   │   ├── needs.py           #   الاستبيانات والاحتياجات
│   │   ├── plans.py           #   الخطط السنوية والبنود
│   │   ├── masters.py         #   الماسترز: مراكز، قاعات، مدربون، برامج
│   │   ├── events.py          #   الأحداث والمجموعات والتخصيصات
│   │   ├── nominations.py     #   الترشيحات والاعتذارات والتفويض
│   │   ├── operations.py      #   تنسيق المجموعات: حضور/اختبارات/نتائج/شهادات
│   │   ├── evaluations.py     #   الاستبيانات الورقية الممسوحة
│   │   ├── registrations.py   #   تسجيلات التدريب الفردي/الخارجي
│   │   ├── reports.py         #   التقارير والشهادات والطباعة
│   │   ├── rewards.py         #   مكافآت ومصروفات
│   │   ├── contracts.py       #   أوامر تكليف
│   │   └── timeline.py        #   الخط الزمني للحدث
│   ├── urls.py
│   └── migrations/            # 54 ترحيلًا
│
├── selfservice/               # طلبات الخدمة الذاتية
│   └── models.py              # ServiceRequest + RequestType + RequestHistory
│
├── workflow/                  # محرك المهام والموافقات
│   └── models.py              # Task — مهام موحدة لكل دورات الاعتماد
│
├── sap/                       # تكامل SAP
│   ├── client.py              # عميل OData V2 (HTTP فقط)
│   ├── sync.py                # منطق المزامنة الواردة + السجلات
│   ├── directory.py           # خدمات دليل الهيكل/الموظفين
│   ├── transfer.py            # إرسال النتائج الصادرة
│   └── management/commands/   # sap_check, sync_sap
│
├── templates/                 # قوالب Django (RTL)
│   ├── base.html              # القالب الجذر (sidebar + topbar + modals)
│   ├── accounts/  core/  training/  selfservice/  workflow/  partials/
│   └── training/event_workspace/    # شاشات مساحة عمل الحدث
│
├── static/
│   ├── css/app.css            # نظام التصميم الكامل (متغيرات + مكونات)
│   ├── js/app.js              # النوافذ المنبثقة + النماذج remote + scan
│   ├── js/table.js            # جداول client-side (بحث/فرز/تصدير)
│   ├── fonts/                 # Cairo + Amiri (عربي)
│   ├── brand/                 # الشعار
│   └── letterhead.jpg         # ترويسة الخطابات والشهادات
│
└── media/                     # ملفات المستخدمين (مرفقات، مواد تدريبية)
```

### نمط الكود المتبع

| النمط | التطبيق |
|---|---|
| **CBV + Mixins** | `CapabilityRequiredMixin` يفرض capability قبل أي معالجة |
| **Fragment Modal** | `?modal=1` يعيد جزء HTML فقط، و`data-form-modal` يجلبه fetch — نفس الـ view يخدم صفحة كاملة ونافذة |
| **safe_redirect_target** | كل `next` يمر بتحقق internal — منع open-redirect |
| **audit()** | كل عملية حساسة تسجل فاعل/إجراء/كيان/تفاصيل/طلب في `AuditLog` |
| **employee_page()** | ترقيم موحد لكل الجداول |
| **Transaction.atomic** | الحفظ المركب (مثل الدرجات + إعادة الاحتساب) ذرّي |

---

## 🚀 التشغيل من الصفر

### المتطلبات المسبقة

| المتطلب | الإصدار |
|---|---|
| Python | 3.12+ |
| SQL Server | أي إصدار مدعوم (أو Azure SQL) |
| ODBC Driver | **ODBC Driver 17/18 for SQL Server** |
| (اختياري) | `sap_service` من مستودع الحل الأب للمحاكاة |

### الخطوات

```bash
# 1) استنساخ المستودع
 git clone https://github.com/m-zaher/mawared_portal.git
cd mawared_portal

# 2) إنشاء البيئة الافتراضية
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/macOS

# 3) تثبيت المتطلبات (50 اعتماد مثبّتة)
pip install -r requirements.txt

# 4) إعداد ملف البيئة
copy .env.example .env          # عدّل القيم — أو أنشئ .env يدويًا

# 5) الترحيلات
python manage.py migrate

# 6) التهيئة الأولية (أدوار + إعدادات + بيانات أساسية + مدير)
python manage.py seed

# 7) التشغيل
python manage.py runserver       # http://127.0.0.1:8000
```

### حساب المدير الافتراضي (من `seed`)

| الحقل | القيمة |
|---|---|
| اسم المستخدم | `admin` |
| كلمة المرور | `Aa987654321` |

> ⚠️ غيّر كلمة المرور فورًا في الإنتاج.

### ملفات static

```bash
python manage.py collectstatic   # عند الحاجة (DEBUG يقرأ static/ مباشرة)
```

### بيئة الإنتاج

```bash
# waitress مضمّن في المتطلبات — خادم WSGI جاهز:
waitress-serve --listen=0.0.0.0:8000 config.wsgi:application
```

مع `DJANGO_DEBUG=0` و`DJANGO_HTTPS=1` خلف Reverse Proxy (IIS/Nginx) يقدّم HTTPS.

---

## ⚙️ متغيرات البيئة

ملف `.env` في الجذر — **مطلوب** (التطبيق يرفض الإقلاع بدونه `DJANGO_SECRET_KEY`):

| المتغير | مطلوب | الوصف | الافتراضي |
|---|---|---|---|
| `DJANGO_SECRET_KEY` | ✅ | مفتاح توقيع الجلسات | — (يفشل بدونه) |
| `DJANGO_DEBUG` | | وضع التطوير | `0` |
| `DJANGO_HTTPS` | | فرض HTTPS/security headers | `0` |
| `DJANGO_ALLOWED_HOSTS` | | نطاقات مسموحة (CSV) | `localhost,127.0.0.1` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | | أصول HTTPS موثوقة | — |
| `DB_NAME` | | اسم القاعدة | `MawaredPortal` |
| `DB_USER` / `DB_PASSWORD` | | اعتماد SQL Server | `sa` / — |
| `DB_HOST` / `DB_PORT` | | الخادم والمنفذ | `.` / — |
| `MSSQL_DRIVER` | | تعريف ODBC | `ODBC Driver 17 for SQL Server` |
| `SAP_BASE_URL` | | عنوان خدمة SAP/المحاكاة | `http://127.0.0.1:8100` |
| `SAP_SERVICE_PATH` | | جذر خدمة OData | `/sap/opu/odata/sap/ZHR_MAWARED_SRV` |
| `SAP_CLIENT` | | معرّف Mandant | `100` |
| `SAP_USERNAME` / `SAP_PASSWORD` | | اعتماد Basic Auth | — |
| `SAP_CA_BUNDLE` | | شهادة CA للاتصال الآمن | — |
| `SAP_DISPLAY_NAME` | | الاسم المعروض في الواجهة | `SAP ERP - HCM` |
| `SAP_RESULTS_ENTITY` | | كيان إرسال النتائج | `TrainingResults` |

### مثال `.env` للتطوير المحلي

```ini
DJANGO_SECRET_KEY=change-me-to-a-long-random-string
DJANGO_DEBUG=1
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1

DB_NAME=MawaredPortal
DB_USER=sa
DB_PASSWORD=YourStrong!Passw0rd
DB_HOST=localhost
MSSQL_DRIVER=ODBC Driver 17 for SQL Server

SAP_BASE_URL=http://127.0.0.1:8100
SAP_SERVICE_PATH=/sap/opu/odata/sap/ZHR_MAWARED_SRV
SAP_CLIENT=100
SAP_USERNAME=mawared
SAP_PASSWORD=change-me
```

---

## 🛠️ أوامر الإدارة

| الأمر | الوظيفة |
|---|---|
| `python manage.py migrate` | تطبيق الترحيلات |
| `python manage.py seed` | تهيئة أولية: أدوار، إعدادات، مراجع، جغرافيا، كتالوج، **مدير admin** |
| `python manage.py runserver 8000` | خادم التطوير |
| `python manage.py sap_check` | فحص اتصال SAP/المحاكاة (صحة + بيانات) |
| `python manage.py sync_sap` | تشغيل مزامنة SAP الواردة الآن (بدل الجدولة) |
| `python manage.py createsuperuser` | حساب Django admin إضافي |
| `python manage.py collectstatic` | جمع ملفات static للإنتاج |

---

## 🗺️ خريطة المسارات

| البادئة | التطبيق | المحتوى |
|---|---|---|
| `/admin/` | Django Admin | إدارة Django المباشرة |
| `/` | `core` + `accounts` | تسجيل دخول، لوحة تحكم، إشعارات، طلباتي |
| `/training/` | `training` | كل دورة التدريب (انظر أدناه) |
| `/requests/` | `selfservice` | طلبات الخدمة الذاتية والموافقات |
| `/tasks/` | `workflow` | مركز المهام |
| `/integration/sap/` | `sap` | أدلة SAP الداخلية (وحدات/موظفون/وظائف) |

### أهم مسارات `/training/`

```
/training/                              لوحة التدريب الرئيسية
/training/surveys/                      استبيانات الاحتياجات
/training/needs/                        الاحتياجات التدريبية
/training/plans/                        الخطط السنوية والبنود
/training/programs/                     كتالوج البرامج (+ categories/centers/halls/…)
/training/events/                       الأحداث  →  /events/<id>/?tab=...
/training/operations/                   عمليات تنسيق المجموعات
/training/operations/<group>/           مساحة عمل المجموعة (تبويبات)
/training/assessment/                   الاختبارات والدرجات
/training/results/                      النتائج والاعتماد
/training/reports/                      التقارير والطباعة
/training/records/                      السجلات والموظفون
/training/rewards/                      المكافآت وبياناتها
/training/evaluations/                  قوالب الاستبيانات
/training/nominations/                  الترشيحات
/integration/sap/directory/*            استعراض دليل SAP
```

> **الموارد الماستر** تُقدَّم عبر مسارات ديناميكية من `training/resources.py`:
> `/training/{categories|centers|halls|equipment-types|entity-types|equipment|trainers|coordinators|external-entities|materials|programs}/`

---

## 👥 الأدوار والصلاحيات

النظام مبني على **قدرات (Capabilities)** لا على أدوار جامدة — كل دور يجمع مجموعة قدرات، ومعظمها بنطاق `Global` أو `Org` (وحدة تنظيمية). الأدوار المعرفة في `accounts/permissions.py`:

| الدور | النطاق | الوصف |
|---|---|---|
| `Admin` | Global | وصول كامل + إدارة المستخدمين والأدوار |
| `BasicDataOfficer` | Global | البيانات الأساسية والبرامج والمواد والاحتياجات |
| `TrainingPlanner` | Global | تخطيط شامل: احتياجات، خطط، أحداث، تنسيق، نتائج |
| `TrainingSupervisor` | Global | إشراف على كل قوائم التدريب والتصعيد |
| `ProgramOfficer` | Global | إدارة البرامج التدريبية وبياناتها |
| `EventOfficer` | Global | إنشاء الأحداث وإدارة المجموعات والتنفيذ والنتائج |
| `ApprovalOfficer` | Global | اعتماد البرامج والخطط والأحداث والنتائج والمكافآت |
| `CenterOfficer` | Global | قاعات وتجهيزات المراكز ومتابعة التنفيذ |
| `ResultsOfficer` | Global | مراجعة واعتماد النتائج |
| `CostOfficer` | Global | بيانات التكاليف والمصروفات |
| `IntegrationOfficer` | Global | تكامل SAP والمزامنة |
| `HrOfficer` | — | خدمات العاملين والطلبات الذاتية |
| `RecruitmentOfficer` | — | التوظيف |
| `UnitManager` | Org | مدير وحدة تنظيمية — اعتماد احتياجات وحدته |
| `Coordinator` | Org | منسق تدريب — متابعة مجموعات مسندة + درجات |
| `Trainer` | Org | مدرب — الاطلاع على تكليفاته وتسجيل الدرجات |
| `Employee` | Org | خدمات ذاتية، تسجيل تدريب، نتائج شخصية |
| `Viewer` | Org | اطلاع مقيد بالوحدة فقط |
| `ApprovalOfficerLegacy` | — | توافق مع مسمى قديم |

**مبدأ:** أي مستخدم يرى فقط ما تسمح به قدراته **ونطاقه** — التحقق على مستوى الاستعلام في قاعدة البيانات، لا إخفاء في الواجهة فقط.

---

## 📄 الترخيص والنطاق

مشروع داخلي مخصص — جميع الحقوق محفوظة © الهيئة القومية للبريد.
