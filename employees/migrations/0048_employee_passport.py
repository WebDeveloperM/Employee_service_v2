from django.db import migrations, models


class Migration(migrations.Migration):
    """Паспорт серияси ва рақами. Бўш қатор билан қўшилади: мавжуд ходимлар ўзгармайди."""

    dependencies = [
        ('employees', '0047_employee_archive'),
    ]

    operations = [
        migrations.AddField(
            model_name='employee',
            name='passport_series',
            field=models.CharField(blank=True, default='', max_length=3, verbose_name='Паспорт серияси'),
        ),
        migrations.AddField(
            model_name='employee',
            name='passport_number',
            field=models.CharField(blank=True, default='', max_length=7, verbose_name='Паспорт рақами'),
        ),
    ]
