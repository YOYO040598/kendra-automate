import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0004_unique_kendra_whatsapp"),
    ]

    operations = [
        migrations.AddField(
            model_name="citizen",
            name="pending_service_type",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="pending_citizens",
                to="core.servicetype",
            ),
        ),
    ]
