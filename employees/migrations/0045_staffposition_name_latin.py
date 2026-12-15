from django.db import migrations, models


class Migration(migrations.Migration):
    """Штат лавозимининг лотинча номи (сайтнинг «Özbek (lotin)» тили учун).

    Бўш қатор билан қўшилади: мавжуд ёзувлар ўзгармайди, маълумот автоматик ўгирилмайди.
    """

    dependencies = [
        ('employees', '0044_uzbek_verbose_names'),
    ]

    operations = [
        migrations.AddField(
            model_name='staffposition',
            name='name_latin',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Лавозим (лотин)'),
        ),
    ]
