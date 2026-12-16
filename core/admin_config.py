"""ربط موقع الإدارة المخصص افتراضيًا بدل موقع جانغو العام."""

from django.contrib.admin.apps import AdminConfig


class MawaredAdminConfig(AdminConfig):
    default_site = 'core.admin_site.MawaredAdminSite'
