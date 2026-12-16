from django.db import migrations


def fix_placement(apps, schema_editor):
    """تجهيزات بـ«داخل قاعة» بدون قاعة فعليًا — بيانات غير مكتملة.
    تُحوَّل إلى «مشترك بالمركز» حتى لا تبقى سجلات يتعذر تحريرها وتُحتسب صح في الاحتياج."""
    CenterEquipment = apps.get_model('training', 'CenterEquipment')
    CenterEquipment.objects.filter(placement_type='Hall', hall__isnull=True).update(
        placement_type='Shared')


def revert(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [('training', '0013_seed_need_lookups')]

    operations = [migrations.RunPython(fix_placement, revert)]
