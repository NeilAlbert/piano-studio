from django.urls import path

from . import views

app_name = "dashboards"

urlpatterns = [
    path("calendar/", views.calendar, name="calendar"),
    path("instructor/students/", views.student_list, name="students"),
    path("instructor/students/<int:pk>/", views.student_detail, name="student"),
    path("instructor/students/<int:pk>/notes/<int:note_pk>/delete/", views.delete_note, name="delete_note"),
    path("instructor/payments/", views.payments, name="payments"),
]
