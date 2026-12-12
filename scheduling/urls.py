from django.urls import path

from . import views

app_name = "scheduling"

urlpatterns = [
    path("instructor/availability/", views.availability, name="availability"),
    path("instructor/availability/rules/add/", views.add_rule, name="add_rule"),
    path("instructor/availability/rules/<int:pk>/toggle/", views.toggle_rule, name="toggle_rule"),
    path("instructor/availability/rules/<int:pk>/delete/", views.delete_rule, name="delete_rule"),
    path("instructor/availability/exceptions/add/", views.add_exception, name="add_exception"),
    path("instructor/availability/exceptions/<int:pk>/delete/", views.delete_exception, name="delete_exception"),
    path("slots/", views.slots, name="slots"),
]
