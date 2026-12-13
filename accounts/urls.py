from django.urls import path

from dashboards import views as dashboards

from . import views

app_name = "accounts"

urlpatterns = [
    path("dashboard/", views.dashboard, name="dashboard"),
    path("dashboard/member/", dashboards.family_home, name="member_home"),
    path("dashboard/instructor/", dashboards.instructor_home, name="instructor_home"),
    path("profile/", views.profile, name="profile"),
]
