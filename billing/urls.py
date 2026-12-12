from django.urls import path

from . import views

app_name = "billing"

urlpatterns = [
    path("packages/", views.my_packages, name="packages"),
    path("packages/<int:pk>/buy/", views.buy_package, name="buy_package"),
    path("bookings/<int:pk>/pay/", views.pay_booking, name="pay_booking"),
    path("payments/", views.payment_history, name="history"),
    path("payments/callback/", views.callback, name="callback"),
    path("payments/webhook/", views.webhook, name="webhook"),
    path("payments/<str:reference>/", views.receipt, name="receipt"),
]
