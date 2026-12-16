from django.db import migrations, models
import django.db.models.deletion


def pin_existing(apps, schema_editor):
    Paper = apps.get_model('training', 'EvaluationPaperForm')
    Response = apps.get_model('training', 'EvaluationResponse')
    alias = schema_editor.connection.alias
    for paper in Paper.objects.using(alias).select_related('link').iterator():
        version = (Response.objects.using(alias).filter(paper_form_id=paper.pk,
                    template_version__isnull=False).values_list('template_version_id', flat=True).first()
                   or paper.link.template_version_id)
        if version:
            Paper.objects.using(alias).filter(pk=paper.pk).update(template_version_id=version)


class Migration(migrations.Migration):
    dependencies = [('training', '0046_evaluation_question_archived')]
    operations = [
        migrations.AddField(model_name='evaluationpaperform', name='template_version',
            field=models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='paper_forms', to='training.evaluationtemplateversion',
                                    verbose_name='إصدار الاستمارة')),
        migrations.RunPython(pin_existing, migrations.RunPython.noop),
    ]
