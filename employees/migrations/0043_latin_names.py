from django.db import migrations, models


class Migration(migrations.Migration):
    """Лотинча (янги алифбо) номлар — сайтнинг «Özbek (lotin)» тили учун.

    Ҳаммаси бўш қатор билан қўшилади (эски ёзувларга таъсир қилмайди): бўш бўлса, сайт кириллчадан автоматик ўгиради.
    """

    dependencies = [
        ('employees', '0042_remove_timekeeper_role'),
    ]

    operations = [
        migrations.AddField(
            model_name='department',
            name='name_latin',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Название цеха (латиница)'),
        ),
        migrations.AddField(
            model_name='department',
            name='boss_full_name_latin',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Руководитель цеха (латиница)'),
        ),
        migrations.AddField(
            model_name='positioncategory',
            name='name_latin',
            field=models.CharField(blank=True, default='', max_length=100, verbose_name='Название (латиница)'),
        ),
        migrations.AddField(
            model_name='employeecategory',
            name='name_latin',
            field=models.CharField(blank=True, default='', max_length=100, verbose_name='Название (латиница)'),
        ),
        migrations.AddField(
            model_name='workschedule',
            name='name_latin',
            field=models.CharField(blank=True, default='', max_length=100, verbose_name='Название (латиница)'),
        ),
        migrations.AddField(
            model_name='section',
            name='name_latin',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Название отдела (латиница)'),
        ),
        migrations.AddField(
            model_name='employee',
            name='first_name_latin',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Имя (латиница)'),
        ),
        migrations.AddField(
            model_name='employee',
            name='last_name_latin',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Фамилия (латиница)'),
        ),
        migrations.AddField(
            model_name='employee',
            name='surname_latin',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Отчество (латиница)'),
        ),
        migrations.AddField(
            model_name='employee',
            name='position_latin',
            field=models.TextField(blank=True, default='', verbose_name='Должность (латиница)'),
        ),
    ]
