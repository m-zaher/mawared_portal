from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0042_single_reward_setting_per_category'),
    ]

    operations = [
        migrations.AlterField(
            model_name='externaltrainingrequest',
            name='location',
            field=models.CharField(blank=True, max_length=200, verbose_name='مكان انعقاد التدريب'),
        ),
    ]
