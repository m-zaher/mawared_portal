from django.db import migrations, models


def populate_request_codes(apps, schema_editor):
    request_model = apps.get_model('training', 'NeedsSurveyRequest')
    for request in request_model.objects.filter(code__isnull=True).iterator():
        request.code = f'REQ-{request.pk:05d}'
        request.save(update_fields=['code'])


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0026_alter_needssurveyrequest_status'),
    ]

    operations = [
        migrations.AddField(
            model_name='needssurveyrequest',
            name='code',
            field=models.CharField(blank=True, max_length=30, null=True, verbose_name='الكود'),
        ),
        migrations.RunPython(populate_request_codes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='needssurveyrequest',
            name='code',
            field=models.CharField(blank=True, max_length=30, unique=True, verbose_name='الكود'),
        ),
    ]
