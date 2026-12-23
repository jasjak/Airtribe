import django.contrib.postgres.indexes
from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('kb', '0001_initial'),
    ]

    operations = [
        TrigramExtension(),
        migrations.AddIndex(
            model_name='kbentry',
            index=django.contrib.postgres.indexes.GinIndex(
                fields=['question'],
                name='kbentry_question_trgm_idx',
                opclasses=['gin_trgm_ops'],
            ),
        ),
        migrations.AddIndex(
            model_name='kbentry',
            index=django.contrib.postgres.indexes.GinIndex(
                fields=['answer'],
                name='kbentry_answer_trgm_idx',
                opclasses=['gin_trgm_ops'],
            ),
        ),
    ]
