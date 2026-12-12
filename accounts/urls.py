from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("dashboard/", views.dashboard, name="dashboard"),
    path("dashboard/member/", views.member_home, name="member_home"),
    path("dashboard/instructor/", views.instructor_home, name="instructor_home"),
    path("profile/", views.profile, name="profile"),
]
