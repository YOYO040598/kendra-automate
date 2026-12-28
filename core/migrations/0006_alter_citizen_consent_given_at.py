from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0005_pending_service_consent"),
    ]

    operations = [
        migrations.AlterField(
            model_name="citizen",
            name="consent_given_at",
            field=models.DateTimeField(
                blank=True,
                help_text="Timestamp when citizen explicitly accepted the Marathi privacy notice",
                null=True,
            ),
        ),
    ]
