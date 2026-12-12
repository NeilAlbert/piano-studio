from django.urls import path

from . import views

app_name = "content"

urlpatterns = [
    path("", views.home, name="home"),
    path("about/", views.about, name="about"),
    path("lessons/", views.lessons, name="lessons"),
    path("pricing/", views.pricing, name="pricing"),
    path("testimonials/", views.testimonials, name="testimonials"),
    path("faq/", views.faq, name="faq"),
    path("contact/", views.contact, name="contact"),
]
