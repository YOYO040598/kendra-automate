from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_kendramembership"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="kendra",
            constraint=models.UniqueConstraint(
                condition=~models.Q(whatsapp_number=""),
                fields=("whatsapp_number",),
                name="unique_kendra_whatsapp_number",
            ),
        ),
    ]
