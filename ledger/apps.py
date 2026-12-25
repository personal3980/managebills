from django.apps import AppConfig


class LedgerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ledger"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
        from django.db.models.signals import post_delete

        from .models import Client
        from .security import audit_login, audit_logout

        user_logged_in.connect(reset_demo)
        user_logged_in.connect(audit_login)
        user_login_failed.connect(audit_login)
        user_logged_out.connect(audit_logout)
        post_delete.connect(retire_index, sender=Client)


def retire_index(sender, instance, using, **kwargs):
    from .models import RetiredIndex

    RetiredIndex.objects.using(using).get_or_create(namespace=instance.namespace)


def reset_demo(sender, request, **kwargs):
    if request and request.session.pop("demo_id", None) is not None:
        request.session.pop("thread", None)
        request.session.set_expiry(None)
