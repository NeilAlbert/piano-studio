from django.apps import AppConfig
from django.db.models.signals import post_migrate, post_save


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self):
        from .roles import apply_role, sync_instructor_group

        post_migrate.connect(sync_instructor_group, dispatch_uid="sync_instructor_group")

        def _role_changed(sender, instance, **kwargs):
            if not kwargs.get("raw"):
                apply_role(instance)

        post_save.connect(_role_changed, sender="accounts.User", dispatch_uid="apply_user_role", weak=False)
