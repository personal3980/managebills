from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ledger", "0008_self_service_purchase")]

    operations = [
        migrations.RenameField("payment", "stripe_id", "legacy_reference"),
        migrations.AddField(
            "payment",
            "razorpay_order_id",
            models.CharField(max_length=64, unique=True, null=True, blank=True),
        ),
        migrations.AddField(
            "payment",
            "razorpay_payment_id",
            models.CharField(max_length=64, blank=True),
        ),
        migrations.AddField("payment", "test_mode", models.BooleanField(default=False)),
        migrations.AlterField(
            "plan",
            "test_only",
            models.BooleanField(default=False, help_text="Available only in Razorpay test mode."),
        ),
    ]
