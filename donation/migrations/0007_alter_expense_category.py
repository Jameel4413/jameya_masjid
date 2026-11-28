from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('donation', '0006_wordmapping_eidcollection_imam_name_ur_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='expense',
            name='category',
            field=models.CharField(
                choices=[
                    ('UTILITIES', 'Electricity Bill'),
                    ('REPAIR', 'Repairing & Maintenance'),
                    ('CLEANING', 'Cleaning'),
                    ('EVENT', 'Event / Program Expense'),
                    ('OTHER', 'Other Expense'),
                ],
                default='OTHER',
                max_length=20,
            ),
        ),
    ]