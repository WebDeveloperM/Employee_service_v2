from django.db import migrations, models


class Migration(migrations.Migration):
    """Ишга қабул қилиш буйруғи: рақами ва санаси. Бўш қўшилади: мавжуд ходимлар ўзгармайди."""

    dependencies = [
        ('employees', '0048_employee_passport'),
    ]

    operations = [
        migrations.AddField(
            model_name='employee',
            name='hire_order_number',
            field=models.CharField(blank=True, default='', max_length=50, verbose_name='Ишга қабул қилиш буйруғи рақами'),
        ),
        migrations.AddField(
            model_name='employee',
            name='hire_order_date',
            field=models.DateField(blank=True, null=True, verbose_name='Ишга қабул қилиш буйруғи санаси'),
        ),
    ]
