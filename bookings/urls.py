from django.urls import path

from . import views

app_name = "bookings"

urlpatterns = [
    path("book/", views.book, name="book"),
    path("bookings/", views.booking_list, name="list"),
    path("bookings/<int:pk>/", views.booking_detail, name="detail"),
    path("bookings/<int:pk>/cancel/", views.cancel_booking, name="cancel"),
    path("bookings/<int:pk>/reschedule/", views.reschedule_booking, name="reschedule"),
    path("instructor/bookings/", views.instructor_bookings, name="instructor_list"),
    path("instructor/bookings/<int:pk>/outcome/", views.set_outcome, name="outcome"),
]
