from django.apps import AppConfig


class LedgerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ledger"

    def ready(self):
        from django.db.models.signals import post_delete

        from .models import Client

        post_delete.connect(retire_index, sender=Client)


def retire_index(sender, instance, **kwargs):
    from .models import RetiredIndex

    RetiredIndex.objects.get_or_create(namespace=instance.namespace)
