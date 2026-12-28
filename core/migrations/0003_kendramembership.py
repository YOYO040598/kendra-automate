# Generated for explicit Kendra operator membership.
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_whatsappmessage"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="KendraMembership",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("role", models.CharField(choices=[("operator", "Operator"), ("manager", "Manager")], default="operator", max_length=20)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("kendra", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="memberships", to="core.kendra")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="kendra_memberships", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["kendra__name", "user__username"],
                "constraints": [models.UniqueConstraint(fields=("user", "kendra"), name="unique_kendra_user_membership")],
            },
        ),
    ]
