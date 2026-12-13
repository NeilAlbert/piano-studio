from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Piano Studio admin"
admin.site.site_title = "Piano Studio admin"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("allauth.urls")),
    path("", include("accounts.urls")),
    path("", include("scheduling.urls")),
    path("", include("students.urls")),
    path("", include("bookings.urls")),
    path("", include("billing.urls")),
    path("", include("dashboards.urls")),
    path("", include("core.urls")),
    path("", include("content.urls")),
]
