from django.urls import path

from . import views

app_name = "billing"

urlpatterns = [
    path("packages/", views.my_packages, name="packages"),
]
