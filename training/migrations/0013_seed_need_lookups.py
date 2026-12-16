from django.db import migrations


NEED_SOURCES = [
    ('Plan', 'الخطة التدريبية'), ('JobAnalysis', 'تحليل الوظائف'),
    ('Performance', 'تقييم الأداء'), ('Management', 'طلب إداري'),
    ('Compliance', 'متطلبات رقابية'), ('Technology', 'تحديث تقني'), ('Other', 'أخرى'),
]
JUSTIFICATIONS = [
    ('NewTask', 'مهام جديدة'), ('Performance', 'تحسين الأداء'),
    ('Compliance', 'متطلبات قانونية'), ('Technology', 'نظم وتقنية'),
    ('Promotion', 'ترقية ووظائف إشرافية'), ('Customer', 'تحسين الخدمة'), ('Other', 'أخرى'),
]


def seed(apps, schema_editor):
    ReferenceItem = apps.get_model('core', 'ReferenceItem')
    for set_name, rows in (('NeedSource', NEED_SOURCES), ('JustificationReason', JUSTIFICATIONS)):
        for order, (code, name) in enumerate(rows):
            ReferenceItem.objects.get_or_create(
                set=set_name, code=code, defaults={'name': name, 'sort_order': order},
            )


def unseed(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [('training', '0012_evaluationresponse_anonymous_and_more'),
                    ('core', '0001_initial')]

    operations = [migrations.RunPython(seed, unseed)]
