from django.conf import settings
from django.utils.functional import SimpleLazyObject


def site(request):
    from content.models import SiteSettings

    # Lazy: the settings row is only read if a template actually uses it.
    return {"STUDIO_NAME": settings.STUDIO_NAME, "site": SimpleLazyObject(SiteSettings.load)}
