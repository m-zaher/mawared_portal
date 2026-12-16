"""موقع إدارة جانغو المخصص.

لوحة إدارة جانغو أداة تشغيل متقدمة، ولا يجوز أن يصل إليها إلا مدير المنظومة
الأعلى (superuser). بقية المستخدمين — حتى من يملكون ``is_staff`` — يُحوَّلون
إلى شاشة الدخول، وتُطبَّق نفس القاعدة على كل صفحات النماذج والإجراءات.
"""

from django.contrib.admin import AdminSite


class MawaredAdminSite(AdminSite):
    site_header = 'إدارة منظومة الموارد'
    site_title = 'إدارة منظومة الموارد'
    index_title = 'لوحة التحكم المتقدمة'

    def has_permission(self, request):
        return bool(request.user.is_active and request.user.is_superuser)
