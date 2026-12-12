from django.urls import path

from . import views

app_name = "students"

urlpatterns = [
    path("students/", views.student_list, name="list"),
    path("students/<int:pk>/edit/", views.student_edit, name="edit"),
]
